package com.yichen.android

import android.content.Context
import android.content.res.Configuration
import android.graphics.PixelFormat
import android.graphics.PointF
import android.graphics.Rect
import android.hardware.display.DisplayManager
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.ContextThemeWrapper
import android.view.Display
import android.view.Gravity
import android.view.SurfaceControl
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.FrameLayout
import java.lang.ref.WeakReference

internal object MobilePetOverlayGeometry {
    data class Frame(val x: Int, val y: Int, val width: Int, val height: Int)
    fun fit(left: Int, top: Int, right: Int, bottom: Int, x: Int, y: Int, width: Int, height: Int): Frame {
        require(right > left && bottom > top)
        val w = width.coerceIn(1, right - left)
        val h = height.coerceIn(1, bottom - top)
        return Frame(x.coerceIn(left, right - w), y.coerceIn(top, bottom - h), w, h)
    }
}

/** A bounded, non-focusable visual window. No service, microphone, input box or idle poll. */
internal class MobilePetOverlay(context: Context, private val dismissPet: () -> Unit) {
    private val application = context.applicationContext
    private val context by lazy {
        application.createWindowContext(application.getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY),
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, null)
    }
    private val main = Handler(Looper.getMainLooper())
    private val manager by lazy { this.context.getSystemService(WindowManager::class.java) }
    private var root: FrameLayout? = null
    private var pet: MobilePetView? = null
    private var params: WindowManager.LayoutParams? = null
    private var profile = UiDisplayProfile.resolve(100)
    private var source: MobilePetSource? = null
    private var attached = false
    private var suppressed = false
    private var generation = 0L
    private var area = Rect()
    private var desiredFrame: MobilePetOverlayGeometry.Frame? = null
    private var geometryPending = false
    private var displayScale: Pair<Float, Float>? = null
    private var rememberedPlacement: PointF? = null
    private var confirmation: MobilePetConfirmation? = null
    private var confirmationDialog: MobilePetConfirmationDialog? = null
    private val geometryDraw = ViewTreeObserver.OnPreDrawListener { commitGeometry() }

    fun visible() = attached && !suppressed && root?.isAttachedToWindow == true && root?.windowVisibility == View.VISIBLE &&
        Settings.canDrawOverlays(context) && source?.current?.invoke() == true

    fun setDisplayProfile(value: UiDisplayProfile) {
        if (profile.percent == value.percent) return
        profile = value; pet?.setDisplayProfile(value)
    }

    fun show(value: MobilePetSource, power: MobilePetPowerMode) {
        if (!Settings.canDrawOverlays(application) || !value.current()) { hide(); return }
        try {
            if (!attached) {
                check(current.get()?.attached != true || current.get() === this) { "mobile.pet.overlay_already_visible" }
                generation++; suppressed = false
                val ui = ContextThemeWrapper(context, R.style.Theme_Yichen)
                val nextPet = MobilePetView(ui).apply {
                    setDisplayProfile(profile); setSource(value); setPowerMode(power)
                    setOnDoubleTapListener { if (visible()) QuickConversationService.toggle(application) }
                    setOnHoldListener { if (visible()) dismissPet() }
                }
                rememberedPlacement?.let(nextPet::restoreWindowPlacement)
                pet = nextPet
                val nextRoot = object : FrameLayout(ui) {
                    override fun onConfigurationChanged(configuration: Configuration) {
                        super.onConfigurationChanged(configuration)
                        updateViewport()
                    }
                }.apply {
                    tag = "pet:outside"
                    addView(nextPet, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                    addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
                        override fun onViewAttachedToWindow(view: View) = Unit
                        override fun onViewDetachedFromWindow(view: View) { if (attached) hide() }
                    })
                    addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> geometryChanged() }
                }
                root = nextRoot
                params = WindowManager.LayoutParams(1, 1, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN, PixelFormat.TRANSLUCENT).apply {
                    gravity = Gravity.TOP or Gravity.LEFT
                    layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_NEVER
                    title = "Yichen desktop pet"
                    // This owner already applies the safe-area insets in area.
                    setFitInsetsTypes(0)
                }
                updateViewport()
                manager.addView(nextRoot, params)
                attached = true
                observeGeometry()
                current = WeakReference(this)
            } else updateViewport()
            source = value
            pet?.setSource(value); pet?.setPowerMode(power)
            pet?.setPresentationEnabled(true); pet?.setForegroundVisible(!suppressed)
        } catch (_: Exception) { hide() }
    }

    private fun updateViewport() {
        val metrics = manager.maximumWindowMetrics
        val inset = metrics.windowInsets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
        val next = Rect(metrics.bounds.left + inset.left, metrics.bounds.top + inset.top,
            metrics.bounds.right - inset.right, metrics.bounds.bottom - inset.bottom)
        if (next != area || pet?.windowBounds()?.isEmpty != false) {
            area = next
            pet?.setWindowViewport(area.width(), area.height(), ::geometryChanged)
        }
        val scale = context.resources.displayMetrics.let { it.density to it.scaledDensity }
        if (displayScale != scale) { displayScale = scale; pet?.setDisplayProfile(profile) }
        geometryChanged()
    }

    private fun geometryChanged() {
        val bounds = pet?.windowBounds() ?: return
        val layout = params ?: return
        if (bounds.isEmpty) return
        if (area.isEmpty) return
        val frame = MobilePetOverlayGeometry.fit(area.left, area.top, area.right, area.bottom,
            area.left + bounds.left.toInt(), area.top + bounds.top.toInt(), bounds.width().toInt(), bounds.height().toInt())
        if (desiredFrame == frame) return
        desiredFrame = frame
        layout.width = frame.width; layout.height = frame.height; layout.x = frame.x; layout.y = frame.y
        sizeChild(frame.width, frame.height)
        if (attached) observeGeometry()
        if (attached) runCatching { manager.updateViewLayout(root, layout) }.onFailure { hide() }
    }

    private fun sizeChild(width: Int, height: Int) {
        val child = pet ?: return
        val layout = child.layoutParams ?: return
        if (layout.width != width || layout.height != height) {
            layout.width = width; layout.height = height; child.layoutParams = layout
        }
    }

    private fun observeGeometry() {
        val view = root ?: return
        if (!geometryPending && view.viewTreeObserver.isAlive) {
            geometryPending = true
            view.viewTreeObserver.addOnPreDrawListener(geometryDraw)
        }
    }

    private fun finishGeometry() {
        geometryPending = false
        root?.viewTreeObserver?.takeIf { it.isAlive }?.removeOnPreDrawListener(geometryDraw)
    }

    private fun commitGeometry(): Boolean {
        val view = root
        val layout = params
        if (!attached || view == null || layout == null || area.isEmpty) { finishGeometry(); return true }
        if (view.width != layout.width || view.height != layout.height || view.isLayoutRequested) return false
        val location = IntArray(2)
        view.getLocationOnScreen(location)
        val frame = MobilePetOverlayGeometry.fit(area.left, area.top, area.right, area.bottom,
            location[0], location[1], view.width, view.height)
        if (frame.x != location[0] || frame.y != location[1] || frame.width != view.width || frame.height != view.height) {
            // WindowManager coordinates can be rebased by system frames. Correct
            // the observed overflow, not an assumed params == screen mapping.
            layout.x += frame.x - location[0]; layout.y += frame.y - location[1]
            layout.width = frame.width; layout.height = frame.height
            sizeChild(frame.width, frame.height)
            runCatching { manager.updateViewLayout(view, layout) }.onFailure { hide() }
            return false
        }
        finishGeometry()
        return true
    }

    fun showReply(value: MobilePetReply) { if (visible()) { updateViewport(); pet?.showReply(value) } }
    fun clearReply() { pet?.clearReply() }

    fun showConfirmation(value: MobilePetConfirmation?) {
        val next = value?.takeIf { visible() && it.valid() }
        if (next?.key == confirmation?.key && confirmationDialog?.isShowing == true) return
        confirmationDialog?.dismiss(); confirmationDialog = null; confirmation = next
        if (next != null) {
            confirmationDialog = MobilePetConfirmationDialog(ContextThemeWrapper(context, R.style.Theme_Yichen), next,
                { visible() && confirmation?.key == next.key }).also {
                try { it.show() } catch (_: Exception) { it.dismiss(); confirmationDialog = null }
            }
        }
    }

    fun hide() {
        confirmationDialog?.dismiss(); confirmationDialog = null; confirmation = null
        pet?.windowPlacement()?.let { rememberedPlacement = it }
        generation++; suppressed = false
        val previous = root
        val wasAttached = attached
        finishGeometry()
        attached = false
        pet?.setOnDoubleTapListener(null)
        pet?.setOnHoldListener(null)
        pet?.setForegroundVisible(false); pet?.setPresentationEnabled(false); pet?.setSource(null)
        previous?.visibility = View.GONE
        if (wasAttached && previous != null) runCatching { manager.removeViewImmediate(previous) }
        root = null; pet = null; params = null; source = null; area.setEmpty(); desiredFrame = null; displayScale = null
        if (current.get() === this) current.clear()
    }

    fun resetPlacement() {
        hide()
        rememberedPlacement = null
    }

    private fun withoutWindow(action: (() -> Unit, () -> Boolean) -> Unit) {
        val view = root
        val layout = params
        if (view == null || layout == null || !attached) { action({}, { !attached }); return }
        val token = generation
        var restored = false
        val originalFlags = layout.flags
        val originalAlpha = layout.alpha
        val pendingDecision = confirmation
        confirmationDialog?.dismiss(); confirmationDialog = null
        val sameWindow = { attached && generation == token && root === view && params === layout && view.isAttachedToWindow &&
            Settings.canDrawOverlays(context) && source?.current?.invoke() == true }
        val restore = {
            if (!restored) {
                restored = true
                if (sameWindow()) {
                    suppressed = false; layout.flags = originalFlags; layout.alpha = originalAlpha
                    view.alpha = 1f
                    runCatching { manager.updateViewLayout(view, layout); pet?.setForegroundVisible(true) }.onFailure { hide() }
                    pendingDecision?.takeIf { it.valid() && confirmation?.key == it.key }?.let { showConfirmation(it) }
                }
            }
        }
        suppressed = true
        pet?.setForegroundVisible(false)
        view.alpha = 0f; layout.alpha = 0f
        layout.flags = layout.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
        try { manager.updateViewLayout(view, layout) } catch (_: Exception) { hide(); action({}, { !attached }); return }
        val unobstructed = { sameWindow() && suppressed && layout.alpha == 0f && view.alpha == 0f &&
            layout.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE != 0 }
        var delivered = false
        var commits = 0
        lateinit var timeout: Runnable
        fun deliver(ready: Boolean) {
            if (delivered) return
            delivered = true; main.removeCallbacks(timeout)
            action(restore, { ready && unobstructed() })
        }
        fun awaitDraw() {
            if (!unobstructed() || !view.isHardwareAccelerated) { deliver(false); return }
            val surface = view.rootSurfaceControl
            if (surface == null) { deliver(false); return }
            val scheduled = try {
                SurfaceControl.Transaction().use { transaction ->
                    transaction.addTransactionCommittedListener({ main.post(it) }) {
                        if (!delivered) {
                            if (!unobstructed()) deliver(false)
                            else if (++commits == 2) deliver(true) else awaitDraw()
                        }
                    }
                    surface.applyTransactionOnDraw(transaction)
                }.also { if (it) view.invalidate() }
            } catch (_: Exception) { false }
            if (!scheduled) deliver(false)
        }
        timeout = Runnable { deliver(false) }
        main.postDelayed(timeout, 1000)
        awaitDraw()
    }

    companion object {
        private var current = WeakReference<MobilePetOverlay>(null)
        fun withoutWindow(action: (() -> Unit, () -> Boolean) -> Unit) {
            val active = current.get()
            if (active == null) action({}, { current.get()?.attached != true }) else active.withoutWindow(action)
        }
    }
}
