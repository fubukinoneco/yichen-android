package com.yichen.android

import android.content.Context
import android.graphics.Rect
import android.os.Bundle
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.ScrollView

/** The chat follows new layout, not new messages alone. Only user navigation changes that intent. */
internal class LocalChatScrollView(context: Context) : ScrollView(context) {
    data class Viewport(val scrollY: Int, val followBottom: Boolean)

    private data class Anchor(val y: Int, val oldHeight: Int = 0,
        val height: (() -> Int)? = null, val prepending: Boolean = false) {
        fun resolve() = y + (height?.invoke()?.minus(oldHeight) ?: 0)
    }

    private enum class Motion { FRAMEWORK, USER, RETIRED }

    private var sessionId: String? = null
    private var firstRemoteId: String? = null
    private var active = false
    private var followBottom = true
    private var pending: Anchor? = null
    private var touching = false
    private var userScrollDepth = 0
    private var motion = Motion.FRAMEWORK
    private var discardingMotionOffset = false
    private val end: Int
        get() = getChildAt(0)?.let { (it.height - (height - paddingTop - paddingBottom)).coerceAtLeast(0) } ?: 0

    fun viewport() = Viewport((pending?.y ?: scrollY.coerceIn(0, end)).coerceAtLeast(0), followBottom)

    /** Bind before patching rows. Loading an older page must not pull the reader to the tail. */
    fun bindRemoteWindow(id: String, firstId: String?, containsOriginal: (String) -> Boolean) {
        val previous = firstRemoteId
        if (sessionId != id) {
            bindConversation(id, 0, true)
        } else if (previous != null && previous != firstId && containsOriginal(previous)) {
            preserveForHistoryPrepend { getChildAt(0)?.height ?: 0 }
        }
        firstRemoteId = firstId
    }

    fun bindConversation(id: String, position: Int, follows: Boolean) {
        if (sessionId == id) return
        sessionId = id
        followBottom = follows
        pending = Anchor(position.coerceAtLeast(0))
        touching = false
        motion = Motion.RETIRED
        requestLayout()
    }

    fun setViewportActive(value: Boolean) {
        if (active == value) return
        if (!value) {
            if (pending == null && !followBottom) pending = Anchor(viewport().scrollY)
            touching = false
            motion = Motion.RETIRED
        }
        active = value
        if (active) requestLayout()
    }

    fun preserveForHistoryPrepend(measuredContentHeight: () -> Int) {
        followBottom = false
        pending = Anchor(viewport().scrollY, measuredContentHeight(), measuredContentHeight, prepending = true)
        motion = Motion.RETIRED
        requestLayout()
    }

    fun preserveForLeadingChange(removedHeight: Int, oldHeaderHeight: Int, measuredHeaderHeight: () -> Int) {
        if (followBottom || pending?.prepending == true) return
        val anchor = pending
        pending = if (anchor?.height != null) anchor.copy(y = anchor.y - removedHeight)
            else Anchor(viewport().scrollY - removedHeight, oldHeaderHeight, measuredHeaderHeight)
        motion = Motion.RETIRED
        requestLayout()
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        if (!active || sessionId == null || height == 0) return
        val anchor = pending
        if (anchor != null) {
            pending = null
            scrollTo(0, if (followBottom) end else anchor.resolve().coerceIn(0, end))
        } else alignBottom()
    }

    private fun alignBottom() {
        if (active && sessionId != null && followBottom && pending == null && !touching && scrollY != end) {
            // The platform animation was calculated for the old range.
            motion = Motion.RETIRED
            scrollTo(0, end)
        }
    }

    private fun userMoved(previous: Int) {
        if (!active || sessionId == null || pending != null) return
        val currentEnd = end
        val current = scrollY.coerceIn(0, currentEnd)
        if (previous.coerceIn(0, currentEnd) != current || (currentEnd > 0 && scrollY > previous && current == currentEnd))
            followBottom = current == currentEnd
    }

    private inline fun <T> observeUserScroll(block: () -> T): T {
        val before = scrollY
        userScrollDepth += 1
        try { return block() } finally {
            userScrollDepth -= 1
            userMoved(before)
        }
    }

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) touching = true
        val handled = super.dispatchTouchEvent(event)
        if (event.actionMasked == MotionEvent.ACTION_UP || event.actionMasked == MotionEvent.ACTION_CANCEL ||
            (event.actionMasked == MotionEvent.ACTION_DOWN && !handled)) {
            touching = false
            alignBottom()
        }
        return handled
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) motion = Motion.FRAMEWORK
        return if (event.actionMasked == MotionEvent.ACTION_MOVE) observeUserScroll { super.onTouchEvent(event) }
            else super.onTouchEvent(event)
    }

    override fun onNestedScroll(target: View, dxConsumed: Int, dyConsumed: Int, dxUnconsumed: Int, dyUnconsumed: Int) =
        observeUserScroll { super.onNestedScroll(target, dxConsumed, dyConsumed, dxUnconsumed, dyUnconsumed) }

    override fun onGenericMotionEvent(event: MotionEvent): Boolean =
        if (event.actionMasked == MotionEvent.ACTION_SCROLL) observeUserScroll { super.onGenericMotionEvent(event) }
        else super.onGenericMotionEvent(event)

    override fun fling(velocityY: Int) {
        if (!active || pending != null || end == 0 || velocityY == 0) return
        if (velocityY < 0 && scrollY > 0) followBottom = false
        motion = Motion.USER
        super.fling(velocityY)
    }

    override fun executeKeyEvent(event: KeyEvent): Boolean {
        if (event.action != KeyEvent.ACTION_DOWN || !active || pending != null)
            return super.executeKeyEvent(event)
        val up = when (event.keyCode) {
            KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_PAGE_UP, KeyEvent.KEYCODE_MOVE_HOME -> true
            KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_PAGE_DOWN, KeyEvent.KEYCODE_MOVE_END -> false
            KeyEvent.KEYCODE_SPACE -> event.isShiftPressed
            else -> return super.executeKeyEvent(event)
        }
        return observeUserScroll {
            super.executeKeyEvent(event).also { handled ->
                if (end > 0 && handled) {
                    if (up) followBottom = false
                    motion = Motion.USER
                } else if (end > 0 && !up && scrollY >= end) followBottom = true
            }
        }
    }

    override fun performAccessibilityAction(action: Int, arguments: Bundle?): Boolean {
        val up = action == AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD ||
            action == AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_UP.id
        val down = action == AccessibilityNodeInfo.ACTION_SCROLL_FORWARD ||
            action == AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_DOWN.id
        if (!up && !down) return super.performAccessibilityAction(action, arguments)
        return observeUserScroll {
            super.performAccessibilityAction(action, arguments).also { handled ->
                if (active && pending == null && end > 0) {
                    if (handled) {
                        if (up) followBottom = false
                        motion = Motion.USER
                    } else if (down && scrollY >= end) followBottom = true
                }
            }
        }
    }

    override fun requestChildRectangleOnScreen(child: View, rectangle: Rect, immediate: Boolean): Boolean =
        super.requestChildRectangleOnScreen(child, rectangle, immediate).also { moved ->
            if (moved && !immediate && userScrollDepth == 0 && active && pending == null)
                motion = Motion.FRAMEWORK
        }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        // A resize may reveal focused text. Keep that framework adjustment out of user fling tracking.
        val smooth = isSmoothScrollingEnabled
        isSmoothScrollingEnabled = false
        try { super.onSizeChanged(w, h, oldw, oldh) }
        finally { isSmoothScrollingEnabled = smooth }
    }

    override fun computeScroll() {
        val before = scrollY
        // Retire its offset, not the scroller itself. Otherwise a stale fling can intercept the next tap.
        discardingMotionOffset = motion == Motion.RETIRED
        try { super.computeScroll() } finally { discardingMotionOffset = false }
        if (motion == Motion.USER) userMoved(before)
    }

    override fun onOverScrolled(scrollX: Int, scrollY: Int, clampedX: Boolean, clampedY: Boolean) {
        if (!discardingMotionOffset) super.onOverScrolled(scrollX, scrollY, clampedX, clampedY)
    }
}
