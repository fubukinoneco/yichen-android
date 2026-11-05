package com.yichen.android

import android.app.Instrumentation
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Rect
import android.graphics.RectF
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.view.View
import android.view.ViewGroup
import android.view.MotionEvent
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.Spinner
import org.json.JSONObject
import org.json.JSONArray
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Isolated test-APK fixture only. Never grants permission, opens a channel, calls a model or reads a real identity. */
internal object MobilePetModeProbe {
    fun run(activity: MaintenanceFixtureActivity, instrumentation: Instrumentation,
        screenshot: (String) -> Unit = {}, exerciseActualBackground: Boolean = false): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper())
        val report = JSONObject().put("scope", "isolated_pet_modes_and_power").put("paid_calls", 0)
            .put("battery_measured", false).put("business_reply_delivery_tested", false)
        val root = File(activity.filesDir, "maintenance-validation/pet-modes-${UUID.randomUUID()}").canonicalFile
        check(root.toPath().startsWith(activity.filesDir.canonicalFile.toPath()) && root.mkdirs())
        val current = AtomicBoolean(true)
        val scope = MobilePetBinding(root, "pet-mode-fixture-scope", 1, current::get)
        val library = MobilePetLibrary(activity, scope) { false }.library
        val preferences = MobilePetDisplayPreferences(activity, scope).preferences
        val catalogBefore = library.snapshot()
        check(!catalogBefore.enabled && preferences.snapshot() == PetDisplayPreferences.Snapshot())
        val head = File(root, "native_preferences/desktop_pets/catalog.json")
        library.setEnabled(catalogBefore, true, current::get)
        val catalogBytes = head.readBytes()
        lateinit var runtime: MobilePetRuntime
        lateinit var controller: MobilePetController
        lateinit var pet: MobilePetView
        lateinit var settings: LinearLayout
        var cleanupRuntime: MobilePetRuntime? = null
        var cleanupController: MobilePetController? = null
        var backgrounded = false
        try {
            onMain(instrumentation) {
                runtime = MobilePetRuntime(activity, { scope }, { false })
                cleanupRuntime = runtime
                runtime.setAppForeground(true)
                controller = MobilePetController(activity, { scope }, { true }, { false }, runtime = runtime)
                cleanupController = controller
                pet = MobilePetView(activity)
                val preview = FrameLayout(activity).apply {
                    addView(pet, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        (192 * resources.displayMetrics.density).toInt()))
                }
                settings = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; addView(preview) }
                controller.attachChat(pet)
                controller.addSettings(settings, UiDisplayProfile.resolve(100))
                controller.setVisibility(true, true, false)
                activity.showFixture(settings)
            }
            await(instrumentation, "in_app_bitmap") { atlas(pet) != null && pet.isPlaying && pet.width > 0 }
            report.put("in_app_nontransparent_pixels", onMain(instrumentation) { pixels(pet) })
            val sameAtlas = onMain(instrumentation) { checkNotNull(atlas(pet)) }
            onMain(instrumentation) { settings.findViewWithTag<Spinner>("pet:power_mode").setSelection(2) }
            await(instrumentation, "still_preference") { preferences.snapshot().power == MobilePetPowerMode.STILL && !pet.isPlaying }
            Thread.sleep(1200)
            onMain(instrumentation) { check(!pet.isPlaying && column(pet) == 0 && atlas(pet) === sameAtlas) }
            val staticReply = MobilePetReply("fixture-inapp", "conversation", scope.session, 1,
                SystemClock.elapsedRealtime() - 5500, "Still-mode literal reply fixture.")
            onMain(instrumentation) { check(pet.showReply(staticReply) && pet.hasReply && !pet.isPlaying) }
            await(instrumentation, "still_reply_expiry", 1500) { !pet.hasReply && !pet.isPlaying }
            onMain(instrumentation) { settings.findViewWithTag<Spinner>("pet:power_mode").setSelection(1) }
            await(instrumentation, "saver_preference") { preferences.snapshot().power == MobilePetPowerMode.SAVER && pet.isPlaying }
            check(MobilePetPresentation.frameDelay(0, MobilePetPowerMode.SAVER) == 1800L)
            await(instrumentation, "saver_frame_advance", 3500) { column(pet) != 0 }
            onMain(instrumentation) { check(atlas(pet) === sameAtlas) }
            screenshot("pet-modes-settings100")
            onMain(instrumentation) { settings.findViewWithTag<Spinner>("pet:display_mode").setSelection(1) }
            await(instrumentation, "outside_only_hides_inapp") {
                preferences.snapshot().mode == MobilePetDisplayMode.OUTSIDE_APP && pet.visibility == View.GONE && atlas(pet) == null
            }
            onMain(instrumentation) {
                val before = preferences.snapshot()
                preferences.save(before, before.mode, MobilePetPowerMode.STILL, current::get)
                controller.refresh(); runtime.setAppForeground(false)
                if (exerciseActualBackground) { check(activity.moveTaskToBack(true)); backgrounded = true }
            }
            val overlay = onMain(instrumentation) { field(runtime, "overlay") as MobilePetOverlay }
            if (Settings.canDrawOverlays(activity)) {
                await(instrumentation, "real_overlay_bitmap") {
                    runtime.externalVisible() && (field(overlay, "pet") as? MobilePetView)?.let { atlas(it) != null && it.width > 0 } == true
                }
                val outside = onMain(instrumentation) { field(overlay, "pet") as MobilePetView }
                val area = onMain(instrumentation) { (field(overlay, "area") as android.graphics.Rect).let { android.graphics.Rect(it) } }
                val window = onMain(instrumentation) { field(overlay, "params") as android.view.WindowManager.LayoutParams }
                check(window.type == android.view.WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY)
                check(window.width < area.width() && window.height < area.height())
                val spritePixels = onMain(instrumentation) {
                    check(!outside.isPlaying)
                    pixels(outside)
                }
                val response = MobilePetReply("fixture-outside", "conversation", scope.session, 2,
                    SystemClock.elapsedRealtime(), "Outside still-mode literal reply.")
                onMain(instrumentation) { runtime.showReply(response, "conversation", scope.session); check(outside.hasReply && !outside.isPlaying) }
                await(instrumentation, "outside_reply_actual_screen_and_text") {
                    outside.hasReply && pixels(outside) > spritePixels + 100 &&
                        runCatching { screenGeometry(overlay, outside, response.text) }.isSuccess
                }
                val originalGeometry = onMain(instrumentation) { screenGeometry(overlay, outside, response.text) }
                screenshot("pet-modes-outside-still-reply")
                var nextReplyGeneration = 3L
                val edgeGeometry = JSONArray()
                for (percent in listOf(50, 150)) {
                    for ((name, dx, dy) in listOf(Triple("top-left", -100000f, -100000f),
                        Triple("top-right", 100000f, -100000f), Triple("bottom-left", -100000f, 100000f),
                        Triple("bottom-right", 100000f, 100000f))) {
                        val edge = MobilePetReply("fixture-edge-$percent-$name", "conversation", scope.session,
                            nextReplyGeneration++, SystemClock.elapsedRealtime(), "Edge reply stays inside the screen.")
                        onMain(instrumentation) {
                            runtime.clearReply(); runtime.setDisplayProfile(UiDisplayProfile.resolve(percent))
                            drag(outside, dx, dy)
                            runtime.showReply(edge, "conversation", scope.session)
                        }
                        await(instrumentation, "outside_edge_geometry_$percent-$name") {
                            runCatching { screenGeometry(overlay, outside, edge.text) }.isSuccess
                        }
                        edgeGeometry.put(onMain(instrumentation) { screenGeometry(overlay, outside, edge.text)
                            .put("profile_percent", percent).put("position", name) })
                    }
                }
                onMain(instrumentation) { runtime.clearReply(); runtime.setDisplayProfile(UiDisplayProfile.resolve(100)) }
                val expiryResponse = MobilePetReply("fixture-outside-expiry", "conversation", scope.session, nextReplyGeneration++,
                    SystemClock.elapsedRealtime() - 5500, "Expiry fixture.")
                onMain(instrumentation) {
                    runtime.clearReply()
                    runtime.showReply(expiryResponse, "conversation", scope.session)
                    check(outside.hasReply && !outside.isPlaying)
                }
                await(instrumentation, "outside_reply_expiry", 1500) { !outside.hasReply && !outside.isPlaying }
                onMain(instrumentation) { runtime.showReply(expiryResponse, "conversation", scope.session); check(!outside.hasReply) }
                val fence = CountDownLatch(1)
                val ready = AtomicBoolean(false)
                onMain(instrumentation) {
                    MobilePetOverlay.withoutWindow { restore, unobstructed ->
                        ready.set(unobstructed() && !runtime.externalVisible() && !outside.isPlaying)
                        restore(); fence.countDown()
                    }
                }
                check(fence.await(2, TimeUnit.SECONDS) && ready.get()) { "pet_overlay_committed_hide_failed" }
                await(instrumentation, "overlay_restored") { runtime.externalVisible() && atlas(outside) != null }
                onMain(instrumentation) { runtime.setAppForeground(true); check(!runtime.externalVisible() && atlas(outside) == null) }
                check(onMain(instrumentation) { field(overlay, "root") == null })
                report.put("real_window_compact_bounds", true).put("still_external_reply_and_expiry", true)
                    .put("physical_hide_committed_restore", true).put("inapp_transition_removed_window", true)
                    .put("actual_screen_window_and_bubble_bounds", originalGeometry)
                    .put("actual_reply_text_all_lines_visible", true).put("actual_overlay_edge_profile_checks", edgeGeometry)
            } else {
                onMain(instrumentation) {
                    check(!runtime.externalVisible() && field(overlay, "root") == null)
                    controller.refresh()
                    check(settings.findViewWithTag<View>("pet:overlay_permission").visibility == View.VISIBLE)
                }
                report.put("overlay_denied_no_window_and_settings_handoff", true).put("real_window_compact_bounds", false)
            }
            onMain(instrumentation) {
                val before = preferences.snapshot()
                preferences.save(before, MobilePetDisplayMode.BOTH, MobilePetPowerMode.STILL, current::get)
                runtime.setAppForeground(true); controller.refresh(); controller.setVisibility(true, true, false)
            }
            if (!backgrounded) await(instrumentation, "both_inapp_static") { atlas(pet) != null && pet.visibility == View.VISIBLE && !pet.isPlaying }
            check(head.readBytes().contentEquals(catalogBytes))
            onMain(instrumentation) {
                current.set(false); runtime.refresh(); controller.refresh()
                check(!runtime.externalVisible() && atlas(pet) == null)
                controller.release(); runtime.close()
            }
            val displayHead = File(root, "native_preferences/desktop_pet_display.json")
            val bytes = displayHead.readBytes()
            val future = JSONObject(String(bytes)).put("schema_version", 99).toString().toByteArray()
            val backup = File(displayHead.path + ".bak")
            displayHead.writeBytes(future); backup.writeBytes(bytes)
            val atomic = AtomicPetCatalogFile(displayHead)
            check(runCatching { atomic.read() }.isFailure && runCatching { atomic.write(bytes) }.isFailure)
            check(displayHead.readBytes().contentEquals(future) && backup.readBytes().contentEquals(bytes))
            report.put("old_catalog_byte_preserved", true).put("still_no_animation_and_live_bubble", true)
                .put("saver_same_decoded_atlas", true).put("scope_release", true).put("future_backup_byte_preserved", true)
                .put("actual_task_background_exercised", backgrounded)
            return report
        } finally {
            onMain(instrumentation) {
                current.set(false)
                cleanupController?.release()
                cleanupRuntime?.close()
                if (backgrounded) activity.startActivity(Intent(activity, MaintenanceFixtureActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
            }
        }
    }

    private fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun atlas(value: MobilePetView) = field(value, "atlas") as? Bitmap
    private fun column(value: MobilePetView) = field(value, "breathingColumn") as Int
    private fun drag(value: MobilePetView, dx: Float, dy: Float) {
        val now = SystemClock.uptimeMillis()
        for ((action, x, y) in listOf(Triple(MotionEvent.ACTION_DOWN, 5f, 5f),
            Triple(MotionEvent.ACTION_MOVE, dx, dy), Triple(MotionEvent.ACTION_UP, dx, dy))) {
            MotionEvent.obtain(now, now, action, x, y, 0).also { event ->
                try { check(value.onTouchEvent(event)) } finally { event.recycle() }
            }
        }
    }
    private fun screenGeometry(overlay: MobilePetOverlay, value: MobilePetView, text: String): JSONObject {
        val root = checkNotNull(field(overlay, "root") as? FrameLayout)
        val area = Rect(field(overlay, "area") as Rect)
        check(field(overlay, "geometryPending") == false && !root.isLayoutRequested && !value.isLayoutRequested)
        val location = IntArray(2)
        root.getLocationOnScreen(location)
        val window = Rect(location[0], location[1], location[0] + root.width, location[1] + root.height)
        check(!window.isEmpty && area.contains(window) && window.width() < area.width() && window.height() < area.height())
        value.getLocationOnScreen(location)
        val localBubble = RectF(field(value, "bubbleRect") as RectF)
        check(!localBubble.isEmpty && localBubble.left >= 0 && localBubble.top >= 0 &&
            localBubble.right <= value.width && localBubble.bottom <= value.height)
        val bubble = RectF(localBubble).apply { offset(location[0].toFloat(), location[1].toFloat()) }
        check(bubble.left >= area.left && bubble.top >= area.top && bubble.right <= area.right && bubble.bottom <= area.bottom)
        val layout = checkNotNull(field(value, "bubbleLayout") as? android.text.StaticLayout)
        val padding = field(value, "bubblePadding") as Int
        check(layout.text.toString() == text && layout.lineCount > 0)
        check(layout.getLineVisibleEnd(layout.lineCount - 1) == text.length)
        for (line in 0 until layout.lineCount) {
            check(layout.getEllipsisCount(line) == 0 && layout.getLineLeft(line) >= -1f && layout.getLineRight(line) <= layout.width + 1f)
            check(layout.getLineBottom(line) + padding * 2 <= localBubble.height())
        }
        return JSONObject().put("window", JSONArray(listOf(window.left, window.top, window.right, window.bottom)))
            .put("bubble", JSONArray(listOf(bubble.left, bubble.top, bubble.right, bubble.bottom)))
            .put("line_count", layout.lineCount).put("text_fully_visible", true)
    }
    private fun pixels(value: MobilePetView): Int {
        val bitmap = Bitmap.createBitmap(value.width, value.height, Bitmap.Config.ARGB_8888)
        try {
            value.draw(Canvas(bitmap))
            val colors = IntArray(bitmap.width * bitmap.height)
            bitmap.getPixels(colors, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
            return colors.count { it ushr 24 != 0 }.also { check(it > 100) }
        } finally { bitmap.recycle() }
    }
    private fun <T> onMain(instrumentation: Instrumentation, action: () -> T): T {
        var result: T? = null
        val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync {
            try { result = action() } catch (error: Throwable) { failure.set(error) }
        }
        failure.get()?.let { throw it }
        @Suppress("UNCHECKED_CAST") return result as T
    }
    private fun await(instrumentation: Instrumentation, name: String, timeout: Long = 5000, condition: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + timeout
        while (SystemClock.elapsedRealtime() < deadline) {
            if (onMain(instrumentation, condition)) return
            Thread.sleep(25)
        }
        error("pet_mode_probe_timeout:$name")
    }
}
