package com.yichen.android

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs
import kotlin.math.roundToInt

/** Test APK only: mocked reply events and real native bitmap/lifecycle/drag evidence. */
internal object MobilePetProjectionProbe {
    fun run(activity: Activity, screenshot: (String) -> Unit = {}): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "Pet probe must run off the UI thread" }
        val report = JSONObject().put("scope", "app_pet_visual_projection").put("paid_calls", 0)
            .put("battery_measured", false).put("business_reply_delivery_tested", false)
        check(MobilePetPresentation.breathingDurations.contentEquals(longArrayOf(900, 500, 500, 600, 600, 1100)))
        for (percent in listOf(50, 75, 100, 125, 150)) {
            val size = MobilePetPresentation.size(percent)
            for (target in listOf(-1000f, 0f, 1000f, Float.NaN)) {
                val point = MobilePetPresentation.clampedPosition(320, 480, size, size, target, target, 4)
                check(point.x >= 0 && point.y >= 0 && point.x + size <= 320 && point.y + size <= 480)
            }
            val height = (size * 208f / 192f).roundToInt()
            for ((x, y) in listOf(0f to 0f, 1000f to 0f, 0f to 1000f, 1000f to 1000f,
                0f to 240f, 1000f to 240f, 160f to 0f, 160f to 1000f)) {
                val anchor = MobilePetPresentation.clampedPosition(320, 480, size, height, x, y, 4)
                val sprite = RectF(anchor.x, anchor.y, anchor.x + size, anchor.y + height)
                val bubble = checkNotNull(MobilePetPresentation.bubbleSpace(320, 480, sprite, 220, 80, 40, 4, 6)).bounds
                check(bubble.left >= 4 && bubble.top >= 4 && bubble.right <= 316 && bubble.bottom <= 476)
                check(!RectF.intersects(sprite, bubble))
            }
        }
        val events = MobilePetReplyEvents()
        events.offer("r1", "s1", "scope1", listOf("mock reply"), 100, false, true, "s1")
        check(events.peek() == null)
        events.offer("r1", "s1", "scope1", listOf("mock reply"), 100, true, false, "s1")
        check(events.peek() == null)
        events.offer("r1", "s1", "scope1", listOf("mock reply"), 100, true, true, "s2")
        check(events.peek() == null)
        events.offer("r1", "s1", "scope1", listOf(" "), 100, true, true, "s1")
        check(events.peek() == null)
        events.offer("r1", "s1", "scope1", listOf("mock reply"), 100, true, true, "s1")
        val first = checkNotNull(events.peek())
        val consumer = MobilePetReplyConsumer()
        check(consumer.accept(first, "s1", "scope1", true, 101) == first)
        check(consumer.accept(first, "s1", "scope1", true, 102) == null)
        events.clear()
        check(events.peek() == null)
        events.offer("r2", "s1", "scope1", listOf("mock reply 2"), 100, true, true, "s1")
        val second = checkNotNull(events.peek())
        check(consumer.accept(second, "s1", "scope2", true, 102) == null)
        check(consumer.accept(second, "s1", "scope1", true, 103) == null)
        val staleConsumer = MobilePetReplyConsumer()
        check(staleConsumer.accept(first, "s1", "scope1", true, 6100) == null)
        val hiddenConsumer = MobilePetReplyConsumer()
        check(hiddenConsumer.accept(first, "s1", "scope1", false, 101) == null)
        check(hiddenConsumer.accept(first, "s1", "scope1", true, 102) == null)
        check(MobilePetPresentation.replyPreview(listOf("x".repeat(159) + "\uD83D\uDE00"))?.last() == '\u2026')

        lateinit var parent: FrameLayout
        lateinit var pet: MobilePetView
        var cleanupParent: FrameLayout? = null
        var cleanupPet: MobilePetView? = null
        val atlasField = MobilePetView::class.java.getDeclaredField("atlas").apply { isAccessible = true }
        val columnField = MobilePetView::class.java.getDeclaredField("breathingColumn").apply { isAccessible = true }
        val spriteField = MobilePetView::class.java.getDeclaredField("spriteRect").apply { isAccessible = true }
        val bubbleField = MobilePetView::class.java.getDeclaredField("bubbleRect").apply { isAccessible = true }
        val anchorX = MobilePetView::class.java.getDeclaredField("placedX").apply { isAccessible = true }
        val anchorY = MobilePetView::class.java.getDeclaredField("placedY").apply { isAccessible = true }
        fun atlas() = onMain { atlasField.get(pet) as? Bitmap }
        fun spriteBounds(): RectF = onMain {
            RectF(spriteField.get(pet) as RectF).apply { offset(pet.x, pet.y) }
        }
        fun sameBounds(first: RectF, second: RectF) = abs(first.left - second.left) < 0.75f &&
            abs(first.top - second.top) < 0.75f && abs(first.right - second.right) < 0.75f && abs(first.bottom - second.bottom) < 0.75f
        fun dragTo(x: Float, y: Float) = onMain {
            val dx = x - (anchorX.get(pet) as Float)
            val dy = y - (anchorY.get(pet) as Float)
            val now = SystemClock.uptimeMillis()
            for ((action, targetX, targetY) in listOf(Triple(MotionEvent.ACTION_DOWN, 5f, 5f),
                Triple(MotionEvent.ACTION_MOVE, 5f + dx, 5f + dy), Triple(MotionEvent.ACTION_UP, 5f + dx, 5f + dy))) {
                MotionEvent.obtain(now, now, action, targetX, targetY, 0).also { event ->
                    try { check(pet.onTouchEvent(event)) } finally { event.recycle() }
                }
            }
        }
        try {
            onMain {
                val density = activity.resources.displayMetrics.density
                parent = FrameLayout(activity)
                cleanupParent = parent
                pet = MobilePetView(activity).apply { setDraggable(true) }
                cleanupPet = pet
                parent.addView(pet, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                activity.addContentView(parent, ViewGroup.LayoutParams((280 * density).toInt(), (360 * density).toInt()))
                check(atlasField.get(pet) == null && !pet.isPlaying)
                pet.setPresentationEnabled(true)
                pet.setForegroundVisible(true)
            }
            await(10_000, "standing bitmap did not load") { atlas() != null && onMain { pet.width > 0 && pet.height > 0 && pet.isPlaying } }
            val pixels = onMain {
                val bitmap = Bitmap.createBitmap(pet.width, pet.height, Bitmap.Config.ARGB_8888)
                try {
                    pet.draw(Canvas(bitmap))
                    val colors = IntArray(bitmap.width * bitmap.height)
                    bitmap.getPixels(colors, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
                    colors.count { (it ushr 24) != 0 }
                } finally { bitmap.recycle() }
            }
            check(pixels > 100)
            report.put("standing_nontransparent_pixels", pixels)
                .put("atlas_allocation_bytes", onMain { checkNotNull(atlasField.get(pet) as? Bitmap).allocationByteCount })
            val initial = onMain { columnField.getInt(pet) }
            await(2500, "low frequency breathing did not advance") { onMain { columnField.getInt(pet) != initial } }
            check(onMain { columnField.getInt(pet) in 0..5 })
            val anchorChecks = org.json.JSONArray()
            for ((name, targetX, targetY) in listOf(Triple("top-left", -100000f, -100000f),
                Triple("top-right", 100000f, -100000f), Triple("bottom-left", -100000f, 100000f),
                Triple("bottom-right", 100000f, 100000f), Triple("left-edge", -100000f, onMain { parent.height / 2f }))) {
                dragTo(targetX, targetY)
                await(2000, "drag did not settle") { onMain { !pet.isLayoutRequested } }
                val anchor = spriteBounds()
                for ((kind, text) in listOf("short" to "Short visual fixture.", "long" to
                    ("Long visual fixture with wrapping. " + "UnbrokenToken".repeat(14)))) {
                    onMain {
                        check(pet.showReply(MobilePetReply("mock-anchor-$name-$kind", "s1", "scope1", 3,
                            SystemClock.elapsedRealtime(), text)))
                    }
                    await(2000, "reply moved the sprite anchor") { sameBounds(anchor, spriteBounds()) &&
                        onMain { !pet.isLayoutRequested && !(bubbleField.get(pet) as RectF).isEmpty } }
                    onMain {
                        val bubble = RectF(bubbleField.get(pet) as RectF).apply { offset(pet.x, pet.y) }
                        check(bubble.left >= 0 && bubble.top >= 0 && bubble.right <= parent.width && bubble.bottom <= parent.height)
                        check(!RectF.intersects(anchor, bubble))
                    }
                    screenshot("pet-anchor-$name-$kind-visual-fixture")
                    onMain { pet.clearReply() }
                    await(2000, "clearing reply moved the sprite anchor") { sameBounds(anchor, spriteBounds()) &&
                        onMain { !pet.hasReply && !pet.isLayoutRequested } }
                }
                anchorChecks.put(JSONObject().put("position", name).put("x", anchor.left).put("y", anchor.top)
                    .put("show_clear_anchor_unchanged", true))
            }
            report.put("reply_anchor_checks", anchorChecks)
            val standingWidth = onMain { pet.width }
            onMain {
                check(pet.showReply(MobilePetReply("mock-bubble", "s1", "scope1", 1,
                    SystemClock.elapsedRealtime(), "Mocked test reply, not a business message.")))
            }
            await(2000, "bubble layout did not widen") { onMain { pet.hasReply && pet.width > standingWidth } }
            onMain {
                val now = SystemClock.uptimeMillis()
                for ((action, x, y) in listOf(Triple(MotionEvent.ACTION_DOWN, 5f, 5f),
                    Triple(MotionEvent.ACTION_MOVE, 100000f, 100000f), Triple(MotionEvent.ACTION_UP, 100000f, 100000f))) {
                    MotionEvent.obtain(now, now, action, x, y, 0).also { event ->
                        try { check(pet.onTouchEvent(event)) } finally { event.recycle() }
                    }
                }
                check(pet.x >= 0 && pet.y >= 0 && pet.x + pet.width <= parent.width && pet.y + pet.height <= parent.height)
                parent.layoutParams = parent.layoutParams.apply { width = 160; height = 150 }
            }
            await(2000, "resize did not clamp complete pet bounds") { onMain {
                parent.width == 160 && parent.height == 150 && pet.x >= 0 && pet.y >= 0 &&
                    pet.x + pet.width <= parent.width && pet.y + pet.height <= parent.height
            } }
            screenshot("pet-anchor-parent-shrunk-visual-fixture")
            onMain { pet.performClick(); check(!pet.hasReply) }
            await(2000, "click did not settle") { onMain { !pet.isLayoutRequested } }
            val beforeExpiry = spriteBounds()
            onMain {
                check(pet.showReply(MobilePetReply("mock-expiry", "s1", "scope1", 2,
                    SystemClock.elapsedRealtime() - 5500, "Mocked expiry.")))
            }
            await(2000, "bubble expiry moved the sprite anchor") { onMain { !pet.hasReply && !pet.isLayoutRequested } &&
                sameBounds(beforeExpiry, spriteBounds()) }
            onMain { pet.setForegroundVisible(false); check(!pet.isPlaying && !pet.hasReply) }
            check(atlas() == null)
            SystemClock.sleep(600)
            check(atlas() == null && onMain { !pet.isPlaying })
            onMain { pet.setForegroundVisible(true) }
            await(10_000, "foreground pet did not reload") { atlas() != null }
            onMain { parent.visibility = View.GONE }
            check(atlas() == null && onMain { !pet.isPlaying && !pet.hasReply })
            onMain { parent.visibility = View.VISIBLE }
            await(10_000, "visible pet did not reload") { atlas() != null }
            onMain { pet.setPresentationEnabled(false) }
            check(atlas() == null && onMain { !pet.isPlaying })
            onMain { pet.setPresentationEnabled(true) }
            await(10_000, "enabled pet did not reload") { atlas() != null }
            onMain { parent.removeView(pet) }
            check(atlas() == null && onMain { !pet.isPlaying })
            return report.put("passed", true).put("standing_row", 0).put("frame_columns", 6)
                .put("minimum_frame_delay_ms", 500).put("drag_and_resize_bounds", true)
                .put("hidden_background_disabled_detached_release", true)
                .put("ephemeral_reply_scope_generation_and_expiry", true)
                .put("reply_anchor_preserved_on_show_clear_expiry", true)
                .put("bubble_corner_edge_wrap_and_parent_resize_bounds", true)
        } finally {
            onMain {
                cleanupPet?.setPresentationEnabled(false)
                cleanupParent?.let { (it.parent as? ViewGroup)?.removeView(it) }
            }
        }
    }

    private fun await(timeoutMs: Long, failure: String, predicate: () -> Boolean) {
        val end = SystemClock.elapsedRealtime() + timeoutMs
        while (!predicate()) {
            check(SystemClock.elapsedRealtime() < end) { failure }
            SystemClock.sleep(25)
        }
    }

    private fun <T> onMain(action: () -> T): T {
        val result = AtomicReference<T>()
        val error = AtomicReference<Throwable>()
        val completed = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post {
            try { result.set(action()) } catch (failure: Throwable) { error.set(failure) }
            finally { completed.countDown() }
        }
        check(completed.await(8, TimeUnit.SECONDS)) { "UI callback timed out" }
        error.get()?.let { throw it }
        return result.get()
    }
}
