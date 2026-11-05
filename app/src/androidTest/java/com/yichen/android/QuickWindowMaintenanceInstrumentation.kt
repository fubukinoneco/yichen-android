package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.os.Bundle
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inspector.WindowInspector
import android.widget.EditText
import android.widget.FrameLayout
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/** Model-free tests of the real quick window and Android double-tap recognizer. */
class QuickWindowMaintenanceInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private val mainResumes = AtomicInteger(0)
    private val checks = JSONArray()
    private val screenshots = JSONArray()
    private lateinit var directory: File
    private var stage = "start"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        start()
    }

    override fun callActivityOnResume(activity: Activity) {
        super.callActivityOnResume(activity)
        if (activity is MainActivity) mainResumes.incrementAndGet()
    }

    override fun onStart() {
        val target = targetContext.applicationContext
        val prefs = target.getSharedPreferences("quick_conversation_window", Context.MODE_PRIVATE)
        val appearance = target.getSharedPreferences("quick_conversation_appearance", Context.MODE_PRIVATE)
        val original = prefs.all.toMap()
        val originalAppearance = appearance.all.toMap()
        var pet: MobilePetView? = null
        var container: FrameLayout? = null
        val manager = target.getSystemService(WindowManager::class.java)
        directory = File(target.getExternalFilesDir(null), "quick-window-0171-${UUID.randomUUID()}")
        check(directory.mkdirs())
        File(directory, ".nomedia").writeText("")
        Thread {
            SystemClock.sleep(120_000)
            if (!completed.get()) finishReport(false, "test deadline exceeded")
        }.apply { isDaemon = true; start() }
        var passed = false
        var failure: String? = null
        try {
            stage = "preconditions"
            check(target.packageManager.getPackageInfo(target.packageName, 0).longVersionCode == 72L)
            check(Settings.canDrawOverlays(target)) { "User overlay permission is required" }
            check(window() == null) { "Close the existing quick window before this isolated test" }
            onMain { prefs.edit().clear().commit(); appearance.edit().clear().commit() }

            stage = "foreground_double_tap"
            val activity = startActivitySync(Intent(target, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            waitForIdleSync()
            onMain {
                pet = fixturePet(target)
                container = FrameLayout(activity).apply {
                    addView(pet, FrameLayout.LayoutParams(dp(128), dp(128)))
                }
                activity.addContentView(container, ViewGroup.LayoutParams(dp(160), dp(160)))
            }
            await("attached foreground pet") { pet!!.isShown && pet!!.width > 0 }
            doubleTap(pet!!)
            await("foreground window opened") { window() != null }
            val input = onMainValue { find(window()!!, "quick:input") as EditText }
            onMain { input.setText("Synthetic quick-window draft") }
            capture("foreground-default.png")
            onMain {
                val root = window()!!
                val body = find(root, "quick:messages")!!
                check(root.height > 0 && body.parent is View)
                check((body.parent as View).height >= root.height / 2) { "Content lost to window chrome" }
            }
            record("foreground_double_tap_open_and_compact_layout")
            doubleTap(pet!!)
            await("foreground window closed") { window() == null }
            doubleTap(pet!!)
            await("foreground reopened") { window() != null }
            check(onMainValue { (find(window()!!, "quick:input") as EditText).text.toString() } == "Synthetic quick-window draft")
            record("double_tap_close_reopen_retains_draft")

            stage = "appearance_in_place"
            val oldWindow = window()!!
            onMain {
                appearance.edit().putInt("background_color", 0xFFFFFF)
                    .putInt("transparency", 25).putInt("font_size", 18).commit()
            }
            waitForIdleSync()
            check(window() === oldWindow)
            check(onMainValue { (find(window()!!, "quick:input") as EditText).text.toString() } == "Synthetic quick-window draft")
            check(onMainValue { window()!!.alpha } == 1f) { "Background opacity must not fade all content" }
            onMain {
                val inputNow = find(window()!!, "quick:input") as EditText
                val expectedSize = android.util.TypedValue.applyDimension(android.util.TypedValue.COMPLEX_UNIT_SP,
                    18f, target.resources.displayMetrics)
                check(kotlin.math.abs(inputNow.textSize - expectedSize) < 0.1f)
                val background = window()!!.background as android.graphics.drawable.GradientDrawable
                check(background.color!!.defaultColor == android.graphics.Color.argb(191, 255, 255, 255))
            }
            capture("appearance-large-font.png")
            record("appearance_does_not_recreate_or_clear_draft")
            onMain { quickCommand("dismiss", target) }
            await("closed before background test") { window() == null }
            onMain { (container!!.parent as ViewGroup).removeView(container) }

            stage = "background_double_tap"
            target.startActivity(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            SystemClock.sleep(400)
            val resumesBefore = mainResumes.get()
            onMain {
                pet = fixturePet(target)
                container = FrameLayout(target).apply { addView(pet, FrameLayout.LayoutParams(dp(128), dp(128))) }
                manager.addView(container, WindowManager.LayoutParams(dp(160), dp(160),
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE, PixelFormat.TRANSLUCENT).apply {
                    gravity = Gravity.BOTTOM or Gravity.RIGHT
                })
            }
            await("attached external pet") { pet!!.isShown && pet!!.width > 0 }
            doubleTap(pet!!)
            await("background window opened") { window() != null }
            check(mainResumes.get() == resumesBefore) { "Opening brought MainActivity back to foreground" }
            capture("background-window.png")
            doubleTap(pet!!)
            await("background window closed") { window() == null }
            check(mainResumes.get() == resumesBefore)
            record("background_toggle_does_not_resume_main")

            stage = "double_tap_then_drag"
            val point = floatArrayOf(dp(60).toFloat(), dp(60).toFloat())
            touch(pet!!, point[0], point[1], false)
            SystemClock.sleep(65)
            val down = SystemClock.uptimeMillis()
            event(pet!!, down, MotionEvent.ACTION_DOWN, point[0], point[1])
            event(pet!!, down, MotionEvent.ACTION_MOVE, point[0] + dp(50), point[1])
            event(pet!!, down, MotionEvent.ACTION_UP, point[0] + dp(50), point[1])
            SystemClock.sleep(350)
            check(window() == null) { "A second-touch drag must not toggle" }
            record("second_touch_drag_not_double_tap")
            stage = "complete"
            passed = true
        } catch (error: Throwable) {
            failure = error.javaClass.simpleName + ": " + error.message
        } finally {
            onMain {
                quickCommand("dismiss", target)
                container?.let { view ->
                    if (view.parent is ViewGroup) (view.parent as ViewGroup).removeView(view)
                    else if (view.isAttachedToWindow) manager.removeViewImmediate(view)
                }
                for ((store, saved) in listOf(prefs to original, appearance to originalAppearance)) {
                    val editor = store.edit().clear()
                    for ((key, value) in saved) when (value) {
                        is String -> editor.putString(key, value)
                        is Int -> editor.putInt(key, value)
                        is Long -> editor.putLong(key, value)
                        is Float -> editor.putFloat(key, value)
                        is Boolean -> editor.putBoolean(key, value)
                    }
                    editor.commit()
                }
            }
        }
        finishReport(passed, failure)
    }

    private fun fixturePet(context: Context) = MobilePetView(context).apply {
        setSource(MobilePetSource("gesture-fixture", "Gesture fixture", current = { true }))
        setDraggable(true)
        setPowerMode(MobilePetPowerMode.STILL)
        setPresentationEnabled(true)
        setForegroundVisible(true)
        setOnDoubleTapListener { quickCommand("toggle", context) }
    }

    private fun quickCommand(name: String, context: Context) {
        // Test APK is a debug variant; target is the actual signed release variant.
        val companion = QuickConversationService::class.java.getField("Companion").get(null)
        val method = companion.javaClass.methods.single {
            it.name.substringBefore('$') == name && it.parameterTypes.contentEquals(arrayOf(Context::class.java))
        }
        method.invoke(companion, context)
    }

    private fun event(view: View, down: Long, action: Int, x: Float, y: Float) = onMain {
        val event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, x, y, 0)
        try { check(view.dispatchTouchEvent(event)) } finally { event.recycle() }
    }

    private fun touch(view: View, x: Float, y: Float, pause: Boolean = true) {
        val down = SystemClock.uptimeMillis()
        event(view, down, MotionEvent.ACTION_DOWN, x, y)
        SystemClock.sleep(25)
        event(view, down, MotionEvent.ACTION_UP, x, y)
        if (pause) SystemClock.sleep(65)
    }

    private fun doubleTap(view: View) {
        SystemClock.sleep(android.view.ViewConfiguration.getDoubleTapTimeout().toLong() + 50)
        touch(view, dp(60).toFloat(), dp(60).toFloat())
        touch(view, dp(60).toFloat(), dp(60).toFloat(), false)
    }

    private fun window(): View? = onMainValue {
        WindowInspector.getGlobalWindowViews().firstNotNullOfOrNull { find(it, "quick:window") }
    }

    private fun find(view: View, tag: String): View? {
        if (view.tag == tag) return view
        if (view is ViewGroup) for (index in 0 until view.childCount) find(view.getChildAt(index), tag)?.let { return it }
        return null
    }

    private fun await(name: String, condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + 8000
        while (SystemClock.uptimeMillis() < deadline) {
            if (onMainValue(condition)) return
            SystemClock.sleep(80)
        }
        error("Timed out: $name")
    }

    private fun capture(name: String) {
        waitForIdleSync()
        val image = uiAutomation.takeScreenshot() ?: error("Screenshot unavailable")
        File(directory, name).outputStream().use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        image.recycle()
        screenshots.put(name)
    }

    private fun record(name: String) { checks.put(name) }
    private fun dp(value: Int) = (targetContext.resources.displayMetrics.density * value).toInt()
    private fun onMain(action: () -> Unit) {
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) action() else runOnMainSync(action)
    }
    private fun <T> onMainValue(action: () -> T): T {
        var result: T? = null
        onMain { result = action() }
        @Suppress("UNCHECKED_CAST")
        return result as T
    }

    private fun finishReport(passed: Boolean, failure: String?) {
        if (!completed.compareAndSet(false, true)) return
        val report = JSONObject().put("passed", passed).put("stage", stage)
            .put("failure", failure).put("checks", checks).put("screenshots", screenshots)
            .put("output_directory", directory.absolutePath).put("model_requests_submitted", 0)
            .put("gesture_delivery", "native_view_dispatch_on_device")
        File(directory, "report.json").writeText(report.toString(2))
        finish(if (passed) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("report_json", report.toString()) })
    }
}
