package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Canvas
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.UUID

internal object ChatBackgroundDeviceProbe {
    fun verifyNativeFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject, evidence: File) {
        val root = File(activity.filesDir, "maintenance-validation/background-${UUID.randomUUID()}")
            .canonicalFile.apply { check(mkdirs()) }
        val store = ChatBackgroundStore(activity, root)
        val original = store.snapshot()
        check(original.image == null && original.transparency == 70 && original.revision == 0L)
        val bitmap = Bitmap.createBitmap(80, 40, Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(Color.RED)
        val bytes = ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
        bitmap.recycle()
        val imported = store.importImage(original, ByteArrayInputStream(bytes)) { true }
        check(imported.image != null && imported.revision == 1L && imported.transparency == 70)
        val selected = store.change(imported, 25, false) { true }
        check(ChatBackgroundStore(activity, root).snapshot() == selected)
        val loaded = store.decode(selected) ?: error("background blank")
        check(loaded.width == 80 && loaded.height == 40 && loaded.getPixel(10, 10) == Color.RED)
        loaded.recycle()
        check(runCatching { store.importImage(selected, ByteArrayInputStream(byteArrayOf(1, 2, 3))) { true } }.isFailure)
        check(store.snapshot() == selected)
        check(runCatching { store.change(imported, 99, false) { true } }.isFailure)
        check(runCatching { store.importImage(selected, ByteArrayInputStream(bytes)) { false } }.isFailure)
        var importCurrent = true
        val revokedInput = object : ByteArrayInputStream(bytes) {
            override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                val count = super.read(buffer, offset, length)
                importCurrent = false
                return count
            }
        }
        check(runCatching { store.importImage(selected, revokedInput) { importCurrent } }.isFailure)
        check(store.snapshot() == selected)
        val imageFile = File(root, "native_preferences/chat_background/${selected.image}")
        check(imageFile.isFile)
        var current = true
        var binding: ChatBackgroundBinding? = ChatBackgroundBinding(root, "fixture-background", 1) { current }
        lateinit var controller: MobileChatBackground
        lateinit var image: ImageView
        lateinit var frame: FrameLayout
        instrumentation.runOnMainSync {
            controller = MobileChatBackground(activity, { binding }, { true })
            image = ImageView(activity)
            frame = FrameLayout(activity).apply {
                setBackgroundColor(Color.WHITE)
                addView(image, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    (200 * activity.resources.displayMetrics.density).toInt()))
            }
            controller.attach(image)
            val settings = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
            settings.addView(frame)
            controller.addSettings(settings, UiDisplayProfile.resolve(100))
            (activity as MaintenanceFixtureActivity).showFixture(settings)
            check(settings.findViewWithTag<View>("display:background-choose") != null)
            check(settings.findViewWithTag<View>("display:background-remove") != null)
        }
        val deadline = android.os.SystemClock.elapsedRealtime() + 5000
        var ready = false
        while (!ready && android.os.SystemClock.elapsedRealtime() < deadline) {
            instrumentation.runOnMainSync { ready = image.drawable != null }
            if (!ready) Thread.sleep(20)
        }
        check(ready)
        val frameEvidence = MaintenanceNativeFrames.await(instrumentation, frame, "chat-background") {
            image.drawable != null
        }
        instrumentation.runOnMainSync {
            check(kotlin.math.abs(image.alpha - .75f) < .001f)
            check(!image.isClickable && !image.isFocusable)
            check(frame.width > 0 && frame.height > 0)
            val rendered = Bitmap.createBitmap(frame.width, frame.height, Bitmap.Config.ARGB_8888)
            frame.draw(Canvas(rendered))
            val pixel = rendered.getPixel(frame.width / 2, frame.height / 2)
            check(Color.red(pixel) >= 250 && Color.green(pixel) in 60..70 && Color.blue(pixel) in 60..70)
            rendered.recycle()
        }
        val screenshot = checkNotNull(instrumentation.uiAutomation.takeScreenshot())
        try {
            File(evidence, "chat-background.png").outputStream().use {
                check(screenshot.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
        } finally { screenshot.recycle() }
        instrumentation.runOnMainSync {
            current = false; binding = null
            controller.refresh()
            check(image.drawable == null)
            controller.release()
        }
        val removed = store.change(selected, 25, true) { true }
        check(removed.image == null && !imageFile.exists())
        val head = File(root, "native_preferences/chat_background/head.json")
        val future = "{\"schema_version\":2,\"revision\":9,\"image\":null,\"transparency\":25}".toByteArray()
        head.writeBytes(future)
        check(runCatching { store.snapshot() }.isFailure)
        check(runCatching { store.change(removed, 50, false) { true } }.isFailure)
        check(head.readBytes().contentEquals(future))
        check(head.delete())
        val pendingHead = File(head.parentFile, "head.json.new")
        val pendingBytes = "unconfirmed-fixture-head".toByteArray()
        pendingHead.writeBytes(pendingBytes)
        check(runCatching { store.snapshot() }.isFailure)
        check(runCatching { store.change(removed, 50, false) { true } }.isFailure)
        check(pendingHead.readBytes().contentEquals(pendingBytes) && !head.exists())
        check(File(root, "native_preferences/chat_background").listFiles()?.none {
            it.name.endsWith(".source") || it.name.endsWith(".png")
        } == true)
        report.put("chat_background", JSONObject().put("native_image_roundtrip", true)
            .put("cold_reopen", true).put("image_alpha_only", true).put("identity_clear", true)
            .put("native_view_composite_pixel", true)
            .put("native_frame", frameEvidence)
            .put("invalid_cancel_cas_preserves", true).put("future_head_preserved", true)
            .put("unconfirmed_new_head_preserved", true))
    }
}
