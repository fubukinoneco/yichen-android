package com.yichen.android

import android.app.Instrumentation
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Test-only window traversal fence, not a detached measure or an arbitrary sleep. */
internal object MaintenanceNativeFrames {
    fun await(instrumentation: Instrumentation, root: View, name: String, timeoutMs: Long = 8000,
        condition: () -> Boolean = { true }): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "fixture_frame_wait_on_main" }
        val settled = CountDownLatch(1)
        val failure = AtomicReference<Throwable>()
        val observation = AtomicReference<JSONObject>()
        var callbackPending = false
        lateinit var observer: ViewTreeObserver
        lateinit var listener: ViewTreeObserver.OnPreDrawListener
        fun ready() = root.isAttachedToWindow && root.isShown && root.hasWindowFocus() &&
            root.width > 0 && root.height > 0 && !root.isLayoutRequested && condition()
        fun remove() {
            if (observer.isAlive) observer.removeOnPreDrawListener(listener)
            if (root.viewTreeObserver !== observer && root.viewTreeObserver.isAlive)
                root.viewTreeObserver.removeOnPreDrawListener(listener)
        }
        instrumentation.runOnMainSync {
            observer = root.viewTreeObserver
            listener = ViewTreeObserver.OnPreDrawListener {
                try {
                    if (settled.count == 0L) remove()
                    else if (ready() && !callbackPending) {
                        callbackPending = true
                        // The callback runs at the following frame, after this traversal has drawn.
                        root.postOnAnimation {
                            callbackPending = false
                            try {
                                if (ready()) {
                                    observation.set(describe(root).put("next_frame_after_pre_draw", true))
                                    remove(); settled.countDown()
                                } else root.postInvalidateOnAnimation()
                            } catch (error: Throwable) { failure.set(error); remove(); settled.countDown() }
                        }
                    } else if (!callbackPending) root.postInvalidateOnAnimation()
                } catch (error: Throwable) { failure.set(error); remove(); settled.countDown() }
                true
            }
            observer.addOnPreDrawListener(listener)
            root.postInvalidateOnAnimation()
        }
        val completed = try { settled.await(timeoutMs, TimeUnit.MILLISECONDS) }
        finally { instrumentation.runOnMainSync { remove() } }
        failure.get()?.let { throw it }
        check(completed && observation.get() != null) { "fixture_frame_timeout:$name" }
        return observation.get()
    }

    fun describe(root: View): JSONObject {
        val texts = descendants(root).filterIsInstance<TextView>()
        return JSONObject().put("root_class", root.javaClass.simpleName)
            .put("attached", root.isAttachedToWindow).put("shown", root.isShown)
            .put("window_focus", root.hasWindowFocus()).put("layout_requested", root.isLayoutRequested)
            .put("width_px", root.width).put("height_px", root.height)
            .put("measured_width_px", root.measuredWidth).put("measured_height_px", root.measuredHeight)
            .put("text_views", texts.size)
            .put("laid_out_visible_text_views", texts.count { it.isShown && it.width > 0 && it.height > 0 })
    }

    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
}
