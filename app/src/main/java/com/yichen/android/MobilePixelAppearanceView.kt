package com.yichen.android

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import java.lang.ref.WeakReference
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.Future
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.floor

internal object MobilePixelPreviewPolicy {
    const val MAX_DECODED_BYTES = 4 * 1024 * 1024

    fun frameIndex(elapsedMs: Long, count: Int, frameMs: Int, once: Boolean): Int {
        if (count <= 1) return 0
        val elapsed = elapsedMs.coerceAtLeast(0) / frameMs.coerceIn(500, 10_000)
        return if (once) elapsed.coerceAtMost((count - 1).toLong()).toInt() else (elapsed % count).toInt()
    }

    fun nextDelay(elapsedMs: Long, count: Int, frameMs: Int, once: Boolean): Long? {
        if (count <= 1 || once && frameIndex(elapsedMs, count, frameMs, true) == count - 1) return null
        val interval = frameMs.coerceIn(500, 10_000).toLong()
        return interval - elapsedMs.coerceAtLeast(0) % interval
    }
}

/** Only the displayed frame is retained. Stale decoding cannot replace a newer source or pose. */
internal class MobilePixelAppearanceView(context: Context) : View(context) {
    private class DecodeTicket {
        private val cancelled = AtomicBoolean()
        private val bitmap = AtomicReference<Bitmap?>()
        fun offer(value: Bitmap?) {
            bitmap.set(value)
            if (cancelled.get()) bitmap.getAndSet(null)?.recycle()
        }
        fun take(): Bitmap? = bitmap.getAndSet(null)
        fun cancel() { cancelled.set(true); bitmap.getAndSet(null)?.recycle() }
    }
    private val main = Handler(Looper.getMainLooper())
    private val paint = Paint().apply { isFilterBitmap = false; isAntiAlias = false; isDither = false }
    private val destination = RectF()
    private var source: MobilePixelSource? = null
    private var bitmap: Bitmap? = null
    private var displayedAsset: String? = null
    private var failedAsset: String? = null
    private var decodingAsset: String? = null
    private var pendingDecode: Future<*>? = null
    private var decodeTicket: DecodeTicket? = null
    private var decoder: ThreadPoolExecutor? = null
    private var step: Runnable? = null
    private var attached = false
    private var foregroundVisible = false
    private var disposed = false
    private var generation = 0L
    private var startedAt = 0L
    private var action = "idle"
    private var direction = "down"
    var onLoadState: ((Boolean?) -> Unit)? = null

    init { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES }

    fun setSource(value: MobilePixelSource?) {
        val changed = source?.key != value?.key
        source = value
        contentDescription = value?.name.orEmpty()
        if (changed) {
            retire()
            action = "idle"; direction = "down"
        }
        updateVisibility()
    }

    fun setPose(action: String, direction: String) {
        if (this.action == action && this.direction == direction) return
        this.action = action; this.direction = direction
        retire(); updateVisibility()
    }

    fun setForegroundVisible(value: Boolean) {
        foregroundVisible = value
        updateVisibility()
    }

    private fun usable() = !disposed && attached && foregroundVisible && isShown &&
        windowVisibility == VISIBLE && source?.current?.invoke() == true

    private fun updateVisibility() {
        if (!usable()) { retire(); return }
        if (startedAt == 0L) startedAt = SystemClock.uptimeMillis()
        showFrame()
    }

    private fun frames() = source?.character?.frames(action, direction).orEmpty()
    private fun elapsed() = (SystemClock.uptimeMillis() - startedAt).coerceAtLeast(0)
    private fun frameMs() = source?.character?.animations?.get(action)?.frameMs ?: 1000
    private fun once() = source?.character?.animations?.get(action)?.playback == "once"

    private fun showFrame() {
        if (!usable()) { retire(); return }
        val frames = frames()
        val index = if (ValueAnimator.areAnimatorsEnabled())
            MobilePixelPreviewPolicy.frameIndex(elapsed(), frames.size, frameMs(), once()) else 0
        val asset = frames.getOrNull(index) ?: return
        if (displayedAsset != asset && failedAsset != asset && decodingAsset != asset) decode(asset)
        scheduleFrame()
    }

    private fun scheduleFrame() {
        step?.let(main::removeCallbacks); step = null
        if (!usable() || !ValueAnimator.areAnimatorsEnabled()) return
        val delay = MobilePixelPreviewPolicy.nextDelay(elapsed(), frames().size, frameMs(), once()) ?: return
        val token = generation
        step = Runnable {
            step = null
            if (generation == token) showFrame()
        }.also { main.postDelayed(it, delay) }
    }

    private fun decode(assetId: String) {
        val selected = source ?: return
        pendingDecode?.cancel(false)
        decodeTicket?.cancel()
        val ticket = DecodeTicket().also { decodeTicket = it }
        val executor = decoder ?: ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS,
            ArrayBlockingQueue(1), { task -> Thread(task, "yichen-pixel-preview").apply { isDaemon = true } }).also { decoder = it }
        executor.purge()
        val token = generation
        decodingAsset = assetId
        if (bitmap == null) onLoadState?.invoke(null)
        val reference = WeakReference(this)
        try {
            pendingDecode = executor.submit {
                val decoded = runCatching {
                    check(selected.current()) { "mobile.pixel.scope_changed" }
                    val bytes = selected.readAsset(assetId)
                    val value = requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size,
                        BitmapFactory.Options().apply { inScaled = false; inPreferredConfig = Bitmap.Config.ARGB_8888 }))
                    if (value.width != selected.character.width || value.height != selected.character.height ||
                        value.allocationByteCount > MobilePixelPreviewPolicy.MAX_DECODED_BYTES / 2) {
                        value.recycle(); error("mobile.pixel.decode_invalid")
                    }
                    if (!selected.current()) { value.recycle(); error("mobile.pixel.scope_changed") }
                    value
                }.getOrNull()
                ticket.offer(decoded)
                main.post {
                    val decoded = ticket.take()
                    val view = reference.get()
                    if (view == null || view.generation != token || !view.usable() || view.source?.key != selected.key ||
                        view.decodeTicket !== ticket) decoded?.recycle()
                    else {
                        view.pendingDecode = null; view.decodingAsset = null; view.decodeTicket = null
                        if (decoded == null) view.failedAsset = assetId
                        else {
                            view.bitmap?.recycle(); view.bitmap = decoded
                            view.displayedAsset = assetId; view.failedAsset = null
                        }
                        view.onLoadState?.invoke(decoded != null)
                        view.invalidate()
                    }
                }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            ticket.cancel(); decodeTicket = null
            decodingAsset = null; failedAsset = assetId
            onLoadState?.invoke(false)
        }
    }

    private fun retire() {
        generation++
        step?.let(main::removeCallbacks); step = null
        pendingDecode?.cancel(false); pendingDecode = null
        decodeTicket?.cancel(); decodeTicket = null
        decoder?.purge()
        decodingAsset = null; displayedAsset = null; failedAsset = null; startedAt = 0L
        bitmap?.recycle(); bitmap = null
        invalidate()
    }

    fun release() {
        disposed = true
        onLoadState = null
        source = null; retire()
        decoder?.shutdownNow(); decoder = null
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); attached = true; updateVisibility() }
    override fun onDetachedFromWindow() {
        attached = false; retire(); decoder?.shutdownNow(); decoder = null
        super.onDetachedFromWindow()
    }
    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (attached) updateVisibility()
    }
    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (attached) updateVisibility()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val side = (144 * resources.displayMetrics.density + .5f).toInt()
        setMeasuredDimension(resolveSize(side, widthMeasureSpec), resolveSize(side, heightMeasureSpec))
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!usable()) { if (bitmap != null || step != null) retire(); return }
        val frame = bitmap ?: return
        val scale = minOf(width.toFloat() / frame.width, height.toFloat() / frame.height)
        val pixelScale = if (scale >= 1f) floor(scale) else scale
        val w = frame.width * pixelScale
        val h = frame.height * pixelScale
        destination.set((width - w) / 2, (height - h) / 2, (width + w) / 2, (height + h) / 2)
        canvas.drawBitmap(frame, null, destination, paint)
    }
}
