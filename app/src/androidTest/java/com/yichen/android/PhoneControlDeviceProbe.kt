package com.yichen.android

import android.app.Activity
import android.app.ActivityManager
import android.app.Dialog
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.ComponentName
import android.graphics.BitmapFactory
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.ColorDrawable
import android.hardware.display.DisplayManager
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.Settings
import android.util.Base64
import android.view.Display
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.text.InputType
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.EditText
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.ref.WeakReference
import java.lang.reflect.Field
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs

/** Test APK only. Physical system callbacks never substitute for the original authorizer. */
internal object PhoneControlDeviceProbe {
    private val targetColor = Color.rgb(200, 30, 40)

    private fun <T> main(instrumentation: Instrumentation, action: () -> T): T {
        val result = AtomicReference<T>()
        val error = AtomicReference<Throwable>()
        instrumentation.runOnMainSync {
            try { result.set(action()) } catch (failure: Throwable) { error.set(failure) }
        }
        error.get()?.let { throw it }
        return result.get()
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
        verifyQuickWindow: Boolean = false) {
        val owner = main(instrumentation) {
            checkNotNull(activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity))
        }
        val port = owner.javaClass.getDeclaredField("deviceReadPort").apply { isAccessible = true }.get(owner) as MobileDeviceReadPort
        val identity = main(instrumentation) {
            owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }.invoke(owner) as JSONObject
        }
        check(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"))
        verifyPort(activity, instrumentation, report, identity.getString("auth_session_id"),
            port::agentControlJson, port::cancelRun, "registered_owner_session", verifyQuickWindow)
    }

    fun verifyNativeFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject,
        verifyQuickWindow: Boolean = true) {
        val session = "test-only-session-" + UUID.randomUUID()
        val alive = AtomicBoolean(true)
        val port = MobileDeviceControlPort({ alive.get() }, { session })
        try {
            verifyPort(activity, instrumentation, report, session, port::agentControlJson, port::cancelRun,
                "test_only_ephemeral_callbacks", verifyQuickWindow)
        } finally {
            alive.set(false)
            port.close()
        }
    }

    fun verifyFocusedTextInputFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject) {
        val session = "test-only-input-" + UUID.randomUUID()
        val active = AtomicBoolean(true)
        val port = MobileDeviceControlPort({ active.get() }, { session })
        val run = "test-only-input-run-" + UUID.randomUUID()
        val result = JSONObject().put("fixture_content_only", true).put("registered_identity", false)
            .put("original_authorizer_verified", false).put("clipboard_used", false).put("model_calls", 0)
        report.put("phone_text_input_system", result)
        val actions = AtomicInteger()
        val edit = main(instrumentation) { EditText(activity).apply {
            id = View.generateViewId(); inputType = InputType.TYPE_CLASS_TEXT; hint = "Fixture note"
            setText("left|right"); setSelection(5)
            setOnEditorActionListener { _, _, _ -> actions.incrementAndGet(); true }
        } }
        val dialog = main(instrumentation) { Dialog(activity).apply {
            setContentView(edit); show()
            checkNotNull(window).setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        } }
        fun editorMatches(type: Int, hint: String): Boolean = main(instrumentation) {
            val field = YichenAccessibilityService::class.java.getDeclaredField("current").apply { isAccessible = true }
            val service = (field.get(null) as WeakReference<*>).get() as? YichenAccessibilityService
            val method = service?.inputMethod
            val info = method?.currentInputEditorInfo
            method?.currentInputStarted == true && info != null && info.fieldId == edit.id && info.inputType == type && info.hintText?.toString() == hint
        }
        fun focus(type: Int, hint: String, value: String) {
            main(instrumentation) {
                edit.inputType = type; edit.hint = hint; edit.setText(value); edit.setSelection(minOf(5, value.length))
                edit.requestFocus()
                activity.getSystemService(InputMethodManager::class.java).apply {
                    restartInput(edit); showSoftInput(edit, InputMethodManager.SHOW_IMPLICIT)
                }
            }
            val deadline = SystemClock.elapsedRealtime() + 6000
            while (!editorMatches(type, hint) && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(50)
            check(editorMatches(type, hint)) { "native_fixture_input_connection_not_bound" }
        }
        fun invoke(text: String) = JSONObject(port.agentControlJson(session, run, "input_text", JSONObject().put("text", text).toString()))
        try {
            focus(InputType.TYPE_CLASS_TEXT, "Fixture note", "left|right")
            val requested = invoke("输入🙂")
            result.put("ordinary_receipt", requested)
            check(requested.getString("status") == "succeeded" &&
                requested.getJSONObject("output").getString("request_status") == "request_dispatched" &&
                !requested.getJSONObject("output").getBoolean("field_content_verified"))
            val deadline = SystemClock.elapsedRealtime() + 6000
            while (main(instrumentation) { edit.text.toString() != "left|输入🙂right" } && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(50)
            check(main(instrumentation) { edit.text.toString() == "left|输入🙂right" }) { "native_fixture_text_insert_not_observed" }
            check(actions.get() == 0) { "native_fixture_input_implicitly_submitted" }
            result.put("actual_short_text_inserted_at_cursor", true).put("existing_prefix_and_suffix_preserved", true)
                .put("actual_implicit_submission_count", actions.get())
            focus(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD, "Fixture password", "synthetic-secret")
            val password = invoke("must-not-insert")
            result.put("password_receipt", password)
            check(password.getString("status") == "failed" && password.getString("error_code") == "input_field_sensitive")
            check(main(instrumentation) { edit.text.toString() == "synthetic-secret" })
            result.put("password_refused_without_edit", true)
            focus(InputType.TYPE_CLASS_TEXT, "Verification code", "synthetic-code")
            val sensitive = invoke("must-not-insert")
            result.put("sensitive_label_receipt", sensitive)
            check(sensitive.getString("status") == "failed" && sensitive.getString("error_code") == "input_field_sensitive")
            check(main(instrumentation) { edit.text.toString() == "synthetic-code" })
            result.put("explicit_sensitive_label_refused_without_edit", true)
            val newline = invoke("line\nsubmit")
            check(newline.getString("status") == "failed" && newline.getString("error_code") == "arguments_invalid")
            check(actions.get() == 0)
            result.put("newline_refused", true).put("actual_no_implicit_submission", true)
        } finally {
            active.set(false); port.close()
            main(instrumentation) {
                activity.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(edit.windowToken, 0)
                if (dialog.isShowing) dialog.dismiss()
            }
        }
    }

    fun verifyNavigationNativeFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject) {
        check(Looper.myLooper() != Looper.getMainLooper()) { "phone_probe_requires_instrumentation_worker" }
        val session = "test-only-session-" + UUID.randomUUID()
        val run = "test-only-native-navigation-" + UUID.randomUUID()
        val alive = AtomicBoolean(true)
        val port = MobileDeviceControlPort({ alive.get() }, { session })
        val result = JSONObject().put("coverage", "actual_native_navigation_only_no_stable_gesture_replay")
            .put("identity_binding", "test_only_ephemeral_callbacks").put("registered_identity", false)
            .put("original_authorizer_verified", false).put("fixture_content_only", true).put("paid_calls", 0)
        report.put("phone_control_system", result)
        var dialog: Dialog? = null
        try {
            val deadline = SystemClock.elapsedRealtime() + 8000
            while (!main(instrumentation) { serviceConnected() } && SystemClock.elapsedRealtime() < deadline)
                SystemClock.sleep(100)
            check(main(instrumentation) { serviceConnected() }) { "native_navigation_service_not_connected" }
            check(!main(instrumentation) { attachedQuickWindow() }) { "native_navigation_existing_quick_window" }
            dialog = main(instrumentation) {
                Dialog(activity).apply {
                    setContentView(TextView(activity).apply { text = "TEST NAVIGATION"; setBackgroundColor(Color.WHITE) })
                    setCancelable(true); setCanceledOnTouchOutside(false); show()
                    checkNotNull(window).apply {
                        clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND or WindowManager.LayoutParams.FLAG_FULLSCREEN)
                        setBackgroundDrawable(ColorDrawable(Color.WHITE))
                        setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                        insetsController?.show(WindowInsets.Type.systemBars())
                    }
                }
            }
            val testDialog = checkNotNull(dialog)
            val focusDeadline = SystemClock.elapsedRealtime() + 6000
            while (!main(instrumentation) { checkNotNull(testDialog.window).decorView.hasWindowFocus() } &&
                SystemClock.elapsedRealtime() < focusDeadline) SystemClock.sleep(50)
            check(main(instrumentation) { checkNotNull(testDialog.window).decorView.hasWindowFocus() }) {
                "native_navigation_dialog_focus_not_observed"
            }
            val back = JSONObject(port.agentControlJson(session, run, "back", "{}"))
            result.put("back_receipt", back)
            check(back.getString("status") == "succeeded") { "native_back_not_accepted" }
            val backDeadline = SystemClock.elapsedRealtime() + 6000
            while (main(instrumentation) { testDialog.isShowing } && SystemClock.elapsedRealtime() < backDeadline) SystemClock.sleep(50)
            check(!main(instrumentation) { testDialog.isShowing }) { "native_back_not_observed" }
            result.put("actual_back_closed_only_test_dialog", true)
            verifySystemNavigation(activity, instrumentation, result, session, run, port::agentControlJson)
        } finally {
            alive.set(false); port.close()
            val idle = !physicalOperationBusy()
            result.put("physical_operation_idle_after_fixture", idle)
            if (idle) main(instrumentation) { dialog?.let { if (it.isShowing) it.dismiss() } }
            else result.put("fixture_cleanup", "opaque_dialog_retained_pending_physical_callback")
        }
    }

    private fun verifyPort(activity: Activity, instrumentation: Instrumentation, report: JSONObject,
        session: String, invoke: (String, String, String, String) -> String, cancel: (String, String) -> Unit,
        identityBinding: String, verifyQuickWindow: Boolean) {
        check(Looper.myLooper() != Looper.getMainLooper()) { "phone_probe_requires_instrumentation_worker" }
        val run = "test-only-native-system-" + UUID.randomUUID()
        val granted = main(instrumentation) {
            val component = ComponentName(activity, YichenAccessibilityService::class.java)
            Settings.Secure.getString(activity.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
                .orEmpty().split(':').any { ComponentName.unflattenFromString(it) == component }
        }
        if (granted) {
            val deadline = SystemClock.elapsedRealtime() + 8000
            while (!main(instrumentation) { serviceConnected() } && SystemClock.elapsedRealtime() < deadline)
                SystemClock.sleep(100)
        }
        val connected = main(instrumentation) { serviceConnected() }
        val result = JSONObject().put("coverage", "actual_native_system_port_not_model_or_core_authorization")
            .put("identity_binding", identityBinding).put("registered_identity", identityBinding == "registered_owner_session")
            .put("original_authorizer_verified", false).put("fixture_content_only", true)
            .put("service_granted", granted).put("service_connected", connected).put("service_enabled", connected)
            .put("paid_calls", 0)
            .put("application_version_code", activity.packageManager.getPackageInfo(activity.packageName, 0).longVersionCode)
        report.put("phone_control_system", result)
        val validSwipe = "{\"start_x\":0.25,\"start_y\":0.5,\"end_x\":0.75,\"end_y\":0.5}"
        for ((operation, arguments) in listOf("tap" to "{\"x\":0.5,\"y\":0.5}", "swipe" to validSwipe)) {
            val stale = JSONObject(invoke("test-only-stale-session", run, operation, arguments))
            check(stale.getString("status") == "failed" && stale.getString("error_code") == "identity_session_changed")
        }
        result.put("stale_session_denied_before_action", true)
        val cancelledRun = run + "-cancelled"
        cancel(session, cancelledRun)
        for ((operation, arguments) in listOf("tap" to "{\"x\":0.5,\"y\":0.5}", "swipe" to validSwipe)) {
            val cancelled = JSONObject(invoke(session, cancelledRun, operation, arguments))
            check(cancelled.getString("status") == "failed" && cancelled.getString("error_code") == "run_cancelled")
        }
        result.put("cancelled_run_denied_before_dispatch", true)
        val invalidSwipes = listOf(
            validSwipe.replace("0.75", "0.25"), validSwipe.replace("0.25", "-0.1"),
            validSwipe.replace("0.25", "NaN"), validSwipe.replace("0.25", "Infinity"),
            validSwipe.replace("0.25", "true"), validSwipe.replace("0.25", "\"0.25\""),
            validSwipe.dropLast(1) + ",\"duration_ms\":99}",
            validSwipe.dropLast(1) + ",\"duration_ms\":2001}",
            validSwipe.dropLast(1) + ",\"duration_ms\":400.5}",
            validSwipe.dropLast(1) + ",\"duration_ms\":true}",
            validSwipe.dropLast(1) + ",\"extra\":1}"
        )
        for (arguments in invalidSwipes) {
            val denied = JSONObject(invoke(session, run, "swipe", arguments))
            check(denied.getString("status") == "failed" && denied.getString("error_code") == "arguments_invalid")
        }
        result.put("invalid_swipe_arguments_denied_before_action", invalidSwipes.size)
        if (!connected) {
            val denied = JSONObject(invoke(session, run, "screenshot", "{}"))
            check(denied.getString("status") == "failed" && denied.getString("error_code") == "accessibility_not_enabled")
            result.put("unconnected_service_denied", true)
                .put("positive_actions", if (granted) "pending_system_service_connection" else "pending_manual_system_grant")
            return
        }
        if (main(instrumentation) { attachedQuickWindow() }) {
            result.put("positive_actions", "pending_existing_quick_window_closed_by_user")
            return
        }
        val bounds = main(instrumentation) {
            val display = checkNotNull(activity.getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY))
            activity.createDisplayContext(display).getSystemService(WindowManager::class.java).maximumWindowMetrics.bounds
        }
        val count = AtomicInteger()
        val tapDown = AtomicReference<Pair<Float, Float>>()
        val tapUp = AtomicReference<Pair<Float, Float>>()
        val button = main(instrumentation) {
            View(activity).apply {
                contentDescription = "Test-only red target"
                background = ColorDrawable(targetColor)
                backgroundTintList = null
                alpha = 1f
                isClickable = true
                setOnTouchListener { _, event ->
                    if (event.actionMasked == MotionEvent.ACTION_DOWN) tapDown.set(event.rawX to event.rawY)
                    if (event.actionMasked == MotionEvent.ACTION_UP) tapUp.set(event.rawX to event.rawY)
                    false
                }
                setOnClickListener { count.incrementAndGet() }
            }
        }
        val dialog = main(instrumentation) {
            val content = FrameLayout(activity).apply {
                setBackgroundColor(Color.WHITE)
                addView(View(activity).apply { setBackgroundColor(Color.rgb(30, 80, 200)) },
                    FrameLayout.LayoutParams(bounds.width() / 4, bounds.height() / 4, Gravity.TOP or Gravity.LEFT))
                addView(View(activity).apply { setBackgroundColor(Color.rgb(30, 170, 100)) },
                    FrameLayout.LayoutParams(bounds.width() / 4, bounds.height() / 4, Gravity.BOTTOM or Gravity.RIGHT))
                addView(TextView(activity).apply { text = "TEST-ONLY PHONE CONTROL"; setTextColor(Color.BLACK) },
                    FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.CENTER_HORIZONTAL))
                addView(button, FrameLayout.LayoutParams(bounds.width() * 3 / 4, bounds.height() / 4, Gravity.CENTER))
            }
            Dialog(activity).apply {
                requestWindowFeature(Window.FEATURE_NO_TITLE)
                setContentView(content)
                checkNotNull(window).apply {
                    setWindowAnimations(0)
                    attributes = attributes.apply { alpha = 1f; dimAmount = 0f }
                    setBackgroundDrawable(ColorDrawable(Color.WHITE))
                    clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND or WindowManager.LayoutParams.FLAG_FULLSCREEN)
                    addFlags(WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN)
                    setDecorFitsSystemWindows(false)
                }
                show()
                checkNotNull(window).apply {
                    setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                    // Immersive confirmation can intercept the upper swipe start. Keep this fixture non-immersive.
                    insetsController?.show(WindowInsets.Type.systemBars())
                }
            }
        }
        var quick: QuickFixture? = null
        try {
            instrumentation.waitForIdleSync()
            val focusDeadline = SystemClock.elapsedRealtime() + 6000
            while (!main(instrumentation) { dialog.isShowing && checkNotNull(dialog.window).decorView.hasWindowFocus() } &&
                SystemClock.elapsedRealtime() < focusDeadline) SystemClock.sleep(50)
            check(main(instrumentation) { dialog.isShowing && checkNotNull(dialog.window).decorView.hasWindowFocus() }) {
                "native_fixture_dialog_focus_not_observed"
            }
            result.put("fixture_dialog_has_focus_before_control", true).put("fixture_immersive_mode", false)
            val target = main(instrumentation) {
                val location = IntArray(2)
                button.getLocationOnScreen(location)
                check(button.width > 0 && button.height > 0)
                Rect(location[0], location[1], location[0] + button.width, location[1] + button.height)
            }
            val x = (target.left + target.width() / 2.0) / (bounds.width() - 1)
            val y = (target.top + target.height() / 2.0) / (bounds.height() - 1)
            check(x in 0.0..1.0 && y in 0.0..1.0)
            var screenshotPosition: JSONObject? = null
            if (verifyQuickWindow && main(instrumentation) { Settings.canDrawOverlays(activity) }) {
                quick = main(instrumentation) { QuickFixture.bind(activity, target) }
                instrumentation.waitForIdleSync()
                main(instrumentation) { checkNotNull(quick).verifyCovers(target) }
                result.put("quick_fixture", "test_only_window_binding_without_service_or_owner_start")
            } else {
                result.put("quick_fixture", if (verifyQuickWindow) "pending_manual_system_overlay_grant" else "not_requested")
            }
            result.put("fixture_drawn_frame", MaintenanceNativeFrames.await(instrumentation,
                main(instrumentation) { checkNotNull(dialog.window).decorView }, "phone-before-screenshot"))
            main(instrumentation) {
                val window = checkNotNull(dialog.window)
                check(window.attributes.windowAnimations == 0 && window.attributes.alpha == 1f && button.alpha == 1f)
                check(button.javaClass == View::class.java && button.backgroundTintList == null)
                val paint = Bitmap.createBitmap(1, 1, Bitmap.Config.ARGB_8888)
                try {
                    val canvas = Canvas(paint)
                    canvas.translate(-button.width / 2f, -button.height / 2f)
                    button.draw(canvas)
                    val pixel = paint.getPixel(0, 0)
                    check(pixel == targetColor) { "native_fixture_target_self_draw_color_invalid" }
                    result.put("fixture_target_self_draw_rgb", JSONArray().put(Color.red(pixel)).put(Color.green(pixel)).put(Color.blue(pixel)))
                } finally { paint.recycle() }
                result.put("fixture_window_animations_disabled", true).put("fixture_target_theme_neutral", true)
                    .put("fixture_window_alpha", window.attributes.alpha).put("fixture_target_alpha", button.alpha)
            }
            val image = JSONObject(invoke(session, run, "screenshot", "{}"))
            check(image.getString("status") == "succeeded") { "native_screenshot_not_succeeded" }
            val output = image.getJSONObject("output")
            val bytes = Base64.decode(output.getString("encoded_base64"), Base64.NO_WRAP)
            File(activity.cacheDir, "maintenance-fixture-native-screen.jpg").writeBytes(bytes)
            val screenshotFile = File(checkNotNull(activity.getExternalFilesDir(null)), "phone-feedback/native-screen-${UUID.randomUUID()}.jpg")
            check(screenshotFile.parentFile!!.mkdirs() || screenshotFile.parentFile!!.isDirectory)
            screenshotFile.writeBytes(bytes)
            result.put("native_jpeg_artifact", screenshotFile.absolutePath)
            val digest = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it.toInt() and 0xff) }
            check(bytes.size == output.getInt("size_bytes") && digest == output.getString("sha256"))
            check(output.getString("mime_type") == "image/jpeg" && output.getString("representation") == "thumbnail")
            check(bytes.size >= 4 && bytes[0] == 0xff.toByte() && bytes[1] == 0xd8.toByte() &&
                bytes[bytes.lastIndex - 1] == 0xff.toByte() && bytes.last() == 0xd9.toByte())
            val bitmap = checkNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size))
            try {
                val scale = minOf(1.0, 640.0 / maxOf(bounds.width(), bounds.height()))
                check(bitmap.width == maxOf(1, (bounds.width() * scale).toInt()) &&
                    bitmap.height == maxOf(1, (bounds.height() * scale).toInt())) { "native_default_display_thumbnail_dimensions_changed" }
                check(bitmap.width == output.getInt("width") && bitmap.height == output.getInt("height") && bytes.size <= 256 * 1024)
                val color = bitmap.getPixel((x * (bitmap.width - 1)).toInt(), (y * (bitmap.height - 1)).toInt())
                result.put("target_pixel_rgb", JSONArray().put(Color.red(color)).put(Color.green(color)).put(Color.blue(color)))
                check(abs(Color.red(color) - Color.red(targetColor)) <= 30 &&
                    abs(Color.green(color) - Color.green(targetColor)) <= 30 &&
                    abs(Color.blue(color) - Color.blue(targetColor)) <= 30) { "native_snapshot_did_not_reveal_red_fixture_under_overlay" }
                val detected = redTargetFromScreenshot(bitmap)
                val detectedX = detected.getDouble("center_x") / (bitmap.width - 1)
                val detectedY = detected.getDouble("center_y") / (bitmap.height - 1)
                val displayX = detectedX * (bounds.width() - 1)
                val displayY = detectedY * (bounds.height() - 1)
                check(displayX > target.left && displayX < target.right && displayY > target.top && displayY < target.bottom) {
                    "native_screenshot_target_does_not_map_to_fixture"
                }
                screenshotPosition = JSONObject().put("x", detectedX).put("y", detectedY)
                result.put("screenshot_target_detection", detected).put("tap_coordinates_from_screenshot", screenshotPosition)
                    .put("mapped_display_x_px", displayX).put("mapped_display_y_px", displayY)
                    .put("screenshot_target_maps_inside_layout", true)
                val pixels = HashSet<Int>()
                for (py in 0 until bitmap.height step maxOf(1, bitmap.height / 20))
                    for (px in 0 until bitmap.width step maxOf(1, bitmap.width / 20)) pixels.add(bitmap.getPixel(px, py))
                check(pixels.size >= 3) { "native_screenshot_blank" }
                result.put("screenshot_width", bitmap.width).put("screenshot_height", bitmap.height)
                    .put("screenshot_bytes", bytes.size).put("screenshot_sha256", digest)
                    .put("screenshot_nonblank", true).put("screenshot_fixture_red_target", true)
            } finally { bitmap.recycle() }
            main(instrumentation) { quick?.verifyRestored() }
            val tap = JSONObject(invoke(session, run, "tap", checkNotNull(screenshotPosition).toString()))
            result.put("screenshot_located_tap_receipt", tap)
            check(tap.getString("status") == "succeeded") { "native_single_tap_not_succeeded" }
            val deadline = SystemClock.elapsedRealtime() + 2000
            while (count.get() == 0 && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(50)
            check(count.get() == 1) { "native_single_tap_not_observed" }
            val expectedTapX = result.getDouble("mapped_display_x_px")
            val expectedTapY = result.getDouble("mapped_display_y_px")
            for ((phase, actual) in listOf("down" to checkNotNull(tapDown.get()), "up" to checkNotNull(tapUp.get()))) {
                result.put("screenshot_tap_${phase}_raw", JSONObject().put("x", actual.first).put("y", actual.second))
                check(abs(actual.first - expectedTapX) <= 3 && abs(actual.second - expectedTapY) <= 3) {
                    "native_screenshot_tap_coordinate_delta_exceeded"
                }
            }
            result.put("actual_screenshot_tap_coordinate_delta_within_3px", true)
            main(instrumentation) { quick?.verifyRestored() }
            check((quick?.clicks?.get() ?: 0) == 0) { "native_single_tap_hit_test_overlay" }
            result.put("actual_single_tap", true).put("actual_single_tap_under_test_overlay", quick != null)
                .put("actual_single_tap_from_screenshot", true).put("fixture_click_count", count.get())
            val touch = main(instrumentation) {
                SwipeTouchView(activity) { quick?.snapshot() ?: JSONObject.NULL }.also { view ->
                    dialog.setContentView(FrameLayout(activity).apply {
                        addView(view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                        addView(TextView(activity).apply { text = "TEST-ONLY FOUR-DIRECTION SWIPE"; setTextColor(Color.BLACK) },
                            FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                                Gravity.TOP or Gravity.CENTER_HORIZONTAL))
                    })
                }
            }
            instrumentation.waitForIdleSync()
            val touchBounds = main(instrumentation) {
                val location = IntArray(2)
                touch.getLocationOnScreen(location)
                check(touch.width > 0 && touch.height > 0)
                Rect(location[0], location[1], location[0] + touch.width, location[1] + touch.height)
            }
            val swipes = JSONArray()
            result.put("actual_swipe_traces", swipes)
            val paths = listOf(
                Triple("right", doubleArrayOf(.25, .5, .75, .5), 100),
                Triple("left", doubleArrayOf(.75, .5, .25, .5), 400),
                Triple("down", doubleArrayOf(.5, .25, .5, .75), 2000),
                Triple("up", doubleArrayOf(.5, .75, .5, .25), null)
            )
            val overlayStressPaths = if (quick != null) List(8) { index ->
                if (index % 2 == 0) Triple("right", doubleArrayOf(.25, .5, .75, .5), 100)
                else Triple("left", doubleArrayOf(.75, .5, .25, .5), 100)
            } else emptyList()
            var verifiedSwipes = 0
            for ((direction, fractions, duration) in paths + overlayStressPaths) {
                val startX = touchBounds.left + fractions[0] * (touchBounds.width() - 1)
                val startY = touchBounds.top + fractions[1] * (touchBounds.height() - 1)
                val endX = touchBounds.left + fractions[2] * (touchBounds.width() - 1)
                val endY = touchBounds.top + fractions[3] * (touchBounds.height() - 1)
                val arguments = JSONObject().put("start_x", startX / (bounds.width() - 1))
                    .put("start_y", startY / (bounds.height() - 1)).put("end_x", endX / (bounds.width() - 1))
                    .put("end_y", endY / (bounds.height() - 1))
                duration?.let { arguments.put("duration_ms", it) }
                val trace = JSONObject().put("requested_direction", direction).put("requested_arguments", arguments)
                    .put("requested_duration_ms", duration ?: 400).put("strict_passed", false)
                    .put("probe_case", if (verifiedSwipes < 4) "four_directions" else "consecutive_overlay_restore_hide")
                    .put("case_index", verifiedSwipes)
                swipes.put(trace)
                main(instrumentation) {
                    touch.resetTrace()
                    trace.put("before", swipeWindowSnapshot(activity, dialog, touch, bounds, quick))
                    check(touch.hasWindowFocus()) { "native_fixture_swipe_focus_not_observed" }
                    quick?.verifyRestored()
                    if (direction in setOf("left", "right")) quick?.verifyCovers(
                        Rect(startX.toInt(), startY.toInt(), startX.toInt() + 2, startY.toInt() + 2))
                }
                val invokedAt = SystemClock.uptimeMillis()
                val swipe = JSONObject(invoke(session, run, "swipe", arguments.toString()))
                trace.put("native_receipt", swipe).put("invocation_uptime_ms", invokedAt)
                    .put("receipt_uptime_ms", SystemClock.uptimeMillis())
                main(instrumentation) {
                    trace.put("at_receipt_touch", touch.snapshot(duration ?: 400))
                        .put("at_receipt_windows", swipeWindowSnapshot(activity, dialog, touch, bounds, quick))
                }
                check(swipe.getString("status") == "succeeded") { "native_${direction}_swipe_not_succeeded" }
                val swipeDeadline = SystemClock.elapsedRealtime() + 2000
                while (!main(instrumentation) { touch.completed() } && SystemClock.elapsedRealtime() < swipeDeadline) SystemClock.sleep(50)
                main(instrumentation) {
                    trace.put("touch", touch.snapshot(duration ?: 400))
                        .put("after", swipeWindowSnapshot(activity, dialog, touch, bounds, quick))
                    quick?.verifyRestored()
                    trace.put("verified_touch", touch.verifyTrace(direction, startX, startY, endX, endY, duration ?: 400))
                }
                check((quick?.clicks?.get() ?: 0) == 0) { "native_swipe_hit_test_overlay" }
                trace.put("strict_passed", true)
                verifiedSwipes += 1
                if (verifiedSwipes == 4) result.put("actual_four_direction_swipes", true)
            }
            result.put("actual_four_direction_swipes", true)
                .put("actual_horizontal_swipes_under_test_overlay", quick != null)
                .put("actual_consecutive_overlay_swipes", verifiedSwipes - 4)
            quick?.let { fixture ->
                val captured = AtomicReference<() -> Unit>()
                val error = AtomicReference<Throwable>()
                val ready = CountDownLatch(1)
                main(instrumentation) {
                    QuickConversationService.withoutWindow { restore, unobstructed ->
                        try { check(unobstructed()); captured.set(restore) }
                        catch (failure: Throwable) { error.set(failure) }
                        finally { ready.countDown() }
                    }
                }
                check(ready.await(2, TimeUnit.SECONDS)) { "test_overlay_frame_callback_not_observed" }
                error.get()?.let { throw it }
                main(instrumentation) {
                    fixture.close()
                    checkNotNull(captured.get()).invoke()
                    checkNotNull(captured.get()).invoke()
                    check(!fixture.root.isAttachedToWindow && !fixture.ownsBinding()) { "late_restore_reopened_closed_test_overlay" }
                }
                result.put("late_restore_did_not_reopen_closed_test_overlay", true)
            }
            val back = JSONObject(invoke(session, run, "back", "{}"))
            check(back.getString("status") == "succeeded")
            val backDeadline = SystemClock.elapsedRealtime() + 6000
            while (main(instrumentation) { dialog.isShowing } && SystemClock.elapsedRealtime() < backDeadline)
                SystemClock.sleep(50)
            check(!main(instrumentation) { dialog.isShowing }) { "native_back_not_observed" }
            result.put("actual_back_closed_only_test_dialog", true)
            verifySystemNavigation(activity, instrumentation, result, session, run, invoke)
        } finally {
            main(instrumentation) {
                result.put("quick_fixture_final", quick?.snapshot() ?: JSONObject.NULL)
                quick?.close()
            }
            val deadline = SystemClock.elapsedRealtime() + 6000
            while (physicalOperationBusy() && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(50)
            val idle = !physicalOperationBusy()
            result.put("physical_operation_idle_after_fixture", idle)
            // Do not expose the prior page to a gesture whose system callback is still unknown.
            if (idle) main(instrumentation) { if (dialog.isShowing) dialog.dismiss() }
            else result.put("fixture_cleanup", "opaque_dialog_retained_pending_physical_callback")
        }
    }

    private fun rectSnapshot(rect: Rect): JSONObject = JSONObject().put("left", rect.left).put("top", rect.top)
        .put("right", rect.right).put("bottom", rect.bottom).put("width", rect.width()).put("height", rect.height())

    /** Locate by decoded JPEG only, without using View coordinates to choose a tap. */
    private fun redTargetFromScreenshot(bitmap: Bitmap): JSONObject {
        val width = bitmap.width
        val height = bitmap.height
        check(width > 1 && height > 1 && width <= 640 && height <= 640)
        val pixels = IntArray(width * height)
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
        val red = BooleanArray(pixels.size) { index ->
            val color = pixels[index]
            Color.red(color) > 140 && Color.red(color) > Color.green(color) + 60 && Color.red(color) > Color.blue(color) + 60
        }
        val visited = BooleanArray(pixels.size)
        val queue = IntArray(pixels.size)
        var bestCount = 0
        var bestX = 0L
        var bestY = 0L
        for (seed in pixels.indices) {
            if (visited[seed] || !red[seed]) continue
            var head = 0
            var tail = 1
            var sumX = 0L
            var sumY = 0L
            queue[0] = seed
            visited[seed] = true
            fun enqueue(index: Int) {
                if (index in pixels.indices && !visited[index] && red[index]) {
                    visited[index] = true; queue[tail++] = index
                }
            }
            while (head < tail) {
                val index = queue[head++]
                val x = index % width
                val y = index / width
                sumX += x; sumY += y
                if (x > 0) enqueue(index - 1)
                if (x + 1 < width) enqueue(index + 1)
                if (y > 0) enqueue(index - width)
                if (y + 1 < height) enqueue(index + width)
            }
            if (tail > bestCount) { bestCount = tail; bestX = sumX; bestY = sumY }
        }
        check(bestCount >= 64) { "native_screenshot_red_target_not_detected" }
        return JSONObject().put("method", "largest_red_component_of_decoded_jpeg")
            .put("pixels", bestCount).put("center_x", bestX.toDouble() / bestCount).put("center_y", bestY.toDouble() / bestCount)
    }

    private fun viewBounds(view: View): Rect {
        val location = IntArray(2)
        view.getLocationOnScreen(location)
        return Rect(location[0], location[1], location[0] + view.width, location[1] + view.height)
    }

    private fun swipeWindowSnapshot(activity: Activity, dialog: Dialog, touch: View, displayBounds: Rect,
        quick: QuickFixture?): JSONObject {
        val window = checkNotNull(dialog.window)
        val visibleFrame = Rect().also { window.decorView.getWindowVisibleDisplayFrame(it) }
        return JSONObject().put("display_bounds", rectSnapshot(displayBounds))
            .put("dialog_current_metrics", rectSnapshot(window.windowManager.currentWindowMetrics.bounds))
            .put("dialog_decor_bounds", rectSnapshot(viewBounds(window.decorView)))
            .put("dialog_visible_frame", rectSnapshot(visibleFrame)).put("touch_bounds", rectSnapshot(viewBounds(touch)))
            .put("dialog_showing", dialog.isShowing).put("dialog_flags", window.attributes.flags)
            .put("dialog_alpha", window.attributes.alpha).put("activity_window_focus", activity.hasWindowFocus())
            .put("touch_window_focus", touch.hasWindowFocus()).put("touch_attached", touch.isAttachedToWindow)
            .put("touch_window_visibility", touch.windowVisibility).put("quick", quick?.snapshot() ?: JSONObject.NULL)
    }

    private fun foregroundPackage(instrumentation: Instrumentation): String? {
        val root = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow ?: return null
        return try { root.packageName?.toString() } finally { root.recycle() }
    }

    private fun awaitForeground(activity: Activity, instrumentation: Instrumentation, observations: JSONObject,
        phase: String, expected: (String?) -> Boolean): String {
        val samples = JSONArray()
        observations.put(phase, samples)
        val deadline = SystemClock.elapsedRealtime() + 6000
        while (SystemClock.elapsedRealtime() < deadline) {
            val actual = foregroundPackage(instrumentation)
            samples.put(JSONObject().put("observed_uptime_ms", SystemClock.uptimeMillis())
                .put("active_window_package", actual ?: JSONObject.NULL)
                .put("fixture_has_window_focus", main(instrumentation) { activity.hasWindowFocus() }))
            if (actual != null && expected(actual)) return actual
            SystemClock.sleep(100)
        }
        error("native_system_foreground_not_observed")
    }

    private fun verifySystemNavigation(activity: Activity, instrumentation: Instrumentation, result: JSONObject,
        session: String, run: String, invoke: (String, String, String, String) -> String) {
        val resolverOutput = ParcelFileDescriptor.AutoCloseInputStream(instrumentation
            .getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).executeShellCommand(
                "cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME"))
            .use { it.bufferedReader().readText() }
        val component = checkNotNull(ComponentName.unflattenFromString(parseHomeComponent(resolverOutput)))
        val launcher = component.packageName
        check(launcher != activity.packageName)
        val observations = JSONObject()
        result.put("navigation_observations", observations).put("resolved_home_launcher", launcher)
            .put("resolved_home_component", component.flattenToShortString())
            .put("home_resolver_source", "test_only_system_shell_package_manager_not_app_visibility_filtered")
        awaitForeground(activity, instrumentation, observations, "before_home") { it == activity.packageName }
        val fixtureView = main(instrumentation) { activity.window.decorView }
        var leftFixture = false
        fun restoreFixture(phase: String) {
            main(instrumentation) {
                val task = checkNotNull(activity.getSystemService(ActivityManager::class.java).appTasks
                    .firstOrNull { it.taskInfo.taskId == activity.taskId })
                task.moveToFront()
            }
            awaitForeground(activity, instrumentation, observations, phase) { it == activity.packageName }
            val deadline = SystemClock.elapsedRealtime() + 6000
            while (!main(instrumentation) { activity.hasWindowFocus() } && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(50)
            main(instrumentation) {
                check(!activity.isFinishing && !activity.isDestroyed && activity.hasWindowFocus() &&
                    activity.window.decorView === fixtureView && fixtureView.isAttachedToWindow) { "original_fixture_activity_not_restored" }
            }
            leftFixture = false
        }
        try {
            leftFixture = true
            val home = JSONObject(invoke(session, run, "home", "{}"))
            observations.put("home_receipt", home).put("home_receipt_uptime_ms", SystemClock.uptimeMillis())
            check(home.getString("status") == "succeeded") { "native_home_not_accepted" }
            val actualHome = awaitForeground(activity, instrumentation, observations, "after_home") { it == launcher }
            check(!main(instrumentation) { activity.hasWindowFocus() }) { "native_home_did_not_leave_fixture" }
            result.put("actual_home_foreground_launcher", actualHome).put("resolved_home_launcher", launcher)
                .put("actual_home_observed", true)
            restoreFixture("restore_after_home")
            result.put("same_fixture_restored_after_home", true)
            leftFixture = true
            val recents = JSONObject(invoke(session, run, "recents", "{}"))
            observations.put("recents_receipt", recents).put("recents_receipt_uptime_ms", SystemClock.uptimeMillis())
            check(recents.getString("status") == "succeeded") { "native_recents_not_accepted" }
            val actualRecents = awaitForeground(activity, instrumentation, observations, "after_recents") {
                it == launcher || it == "com.android.systemui" }
            check(!main(instrumentation) { activity.hasWindowFocus() }) { "native_recents_did_not_leave_fixture" }
            result.put("actual_recents_system_action_accepted", true).put("actual_recents_left_fixture", true)
                .put("actual_recents_foreground_package", actualRecents)
                .put("recents_observation_scope", "system_foreground_transition_not_arbitrary_launcher_layout_or_task_contents")
            restoreFixture("restore_after_recents")
            result.put("same_fixture_restored_after_recents", true)
        } finally {
            if (leftFixture) restoreFixture("restore_after_failure")
        }
    }

    internal fun parseHomeComponent(output: String): String {
        val lines = output.lineSequence().map(String::trim).filter(String::isNotEmpty).toList()
        val component = Regex("[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)+/\\.?[A-Za-z_$][A-Za-z0-9_$]*(?:\\.[A-Za-z_$][A-Za-z0-9_$]*)*")
        val metadata = Regex("priority=-?[0-9]+ preferredOrder=-?[0-9]+ match=0x[0-9a-fA-F]+ specificIndex=-?[0-9]+ isDefault=(?:true|false)")
        check(lines.size in 1..2 && lines.count(component::matches) == 1 &&
            lines.all { component.matches(it) || metadata.matches(it) }) { "native_home_component_resolution_invalid" }
        return lines.single(component::matches)
    }

    /** Only this literal View receives trace events; no other App's content is read. */
    private class SwipeTouchView(activity: Activity, private val quickWindowSnapshot: () -> Any) : View(activity) {
        private var down = false
        private var up = false
        private var cancelled = false
        private var moves = 0
        private var startX = 0f
        private var startY = 0f
        private var endX = 0f
        private var endY = 0f
        private var startTime = 0L
        private var endTime = 0L
        private var downEvents = 0
        private var upEvents = 0
        private var cancelEvents = 0
        private var downEvent: JSONObject? = null
        private var firstMoveEvent: JSONObject? = null
        private var lastMoveEvent: JSONObject? = null
        private var upEvent: JSONObject? = null
        private var cancelEvent: JSONObject? = null

        init { setBackgroundColor(Color.rgb(220, 245, 230)); contentDescription = "Test-only swipe touch area" }

        fun resetTrace() {
            down = false; up = false; cancelled = false; moves = 0
            startX = 0f; startY = 0f; endX = 0f; endY = 0f; startTime = 0L; endTime = 0L
            downEvents = 0; upEvents = 0; cancelEvents = 0
            downEvent = null; firstMoveEvent = null; lastMoveEvent = null; upEvent = null; cancelEvent = null
        }
        fun completed(): Boolean = up || cancelled

        private fun eventSnapshot(event: MotionEvent): JSONObject = JSONObject().put("action_masked", event.actionMasked)
            .put("event_uptime_ms", event.eventTime).put("event_down_uptime_ms", event.downTime)
            .put("received_uptime_ms", SystemClock.uptimeMillis()).put("raw_x_px", event.rawX).put("raw_y_px", event.rawY)
            .put("flags", event.flags).put("touch_bounds", rectSnapshot(viewBounds(this)))
            .put("touch_window_focus", hasWindowFocus()).put("touch_attached", isAttachedToWindow)
            .put("touch_window_visibility", windowVisibility).put("quick_window", quickWindowSnapshot())

        override fun onTouchEvent(event: MotionEvent): Boolean {
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downEvents += 1; downEvent = eventSnapshot(event)
                    down = true; startX = event.rawX; startY = event.rawY; startTime = event.eventTime
                }
                MotionEvent.ACTION_MOVE -> {
                    moves += 1
                    val observation = eventSnapshot(event)
                    if (firstMoveEvent == null) firstMoveEvent = observation
                    lastMoveEvent = observation
                    endX = event.rawX; endY = event.rawY; endTime = event.eventTime
                }
                MotionEvent.ACTION_UP -> {
                    upEvents += 1; upEvent = eventSnapshot(event)
                    up = true; endX = event.rawX; endY = event.rawY; endTime = event.eventTime
                }
                MotionEvent.ACTION_CANCEL -> {
                    cancelEvents += 1; cancelEvent = eventSnapshot(event)
                    cancelled = true; endX = event.rawX; endY = event.rawY; endTime = event.eventTime
                }
            }
            return true
        }

        fun snapshot(expectedDuration: Int): JSONObject {
            val dx = endX - startX; val dy = endY - startY
            val actual = if (!down || dx == 0f && dy == 0f) "none" else if (abs(dx) > abs(dy)) {
                if (dx > 0) "right" else "left"
            } else { if (dy > 0) "down" else "up" }
            return JSONObject().put("direction", actual).put("move_events", moves).put("down", down).put("up", up)
                .put("cancelled", cancelled).put("down_events", downEvents).put("up_events", upEvents).put("cancel_events", cancelEvents)
                .put("start_event_uptime_ms", startTime).put("end_event_uptime_ms", endTime)
                .put("actual_duration_ms", if (down && endTime >= startTime) endTime - startTime else JSONObject.NULL)
                .put("requested_duration_ms", expectedDuration).put("start_x_px", startX).put("start_y_px", startY)
                .put("end_x_px", endX).put("end_y_px", endY).put("down_event", downEvent ?: JSONObject.NULL)
                .put("first_move_event", firstMoveEvent ?: JSONObject.NULL).put("last_move_event", lastMoveEvent ?: JSONObject.NULL)
                .put("up_event", upEvent ?: JSONObject.NULL).put("cancel_event", cancelEvent ?: JSONObject.NULL).put("fixture_only", true)
        }

        fun verifyTrace(direction: String, expectedStartX: Double, expectedStartY: Double,
            expectedEndX: Double, expectedEndY: Double, expectedDuration: Int): JSONObject {
            check(down && up && !cancelled && moves > 0) { "native_${direction}_swipe_motion_not_observed" }
            val dx = endX - startX; val dy = endY - startY
            val actual = if (abs(dx) > abs(dy)) { if (dx > 0) "right" else "left" } else { if (dy > 0) "down" else "up" }
            val tolerance = maxOf(4.0, 4.0 * resources.displayMetrics.density)
            check(actual == direction && abs(startX - expectedStartX) <= tolerance && abs(startY - expectedStartY) <= tolerance &&
                abs(endX - expectedEndX) <= tolerance && abs(endY - expectedEndY) <= tolerance) { "native_${direction}_swipe_coordinates_not_observed" }
            check(endTime > startTime) { "native_swipe_event_time_invalid" }
            return snapshot(expectedDuration)
        }
    }

    private fun physicalOperationBusy(): Boolean = serviceSnapshot()
        .getBoolean("physical_slot_active")

    // The test APK is compiled in debug, but can target an unchanged release APK.
    // Resolve only these two read-only methods, not a guessed Kotlin module suffix.
    private fun serviceRead(name: String, returnType: Class<*>): Any {
        check(name in setOf("connected", "diagnosticSnapshot"))
        val target = YichenAccessibilityService.Companion
        val methods = target.javaClass.declaredMethods.filter {
            (it.name == name || it.name.startsWith("$name\$")) && it.parameterCount == 0 && it.returnType == returnType
        }
        check(methods.size == 1) { "native_service_read_abi_ambiguous" }
        return checkNotNull(methods.single().invoke(target))
    }

    fun serviceConnected(): Boolean = serviceRead("connected", java.lang.Boolean.TYPE) as Boolean
    private fun serviceSnapshot(): JSONObject = serviceRead("diagnosticSnapshot", JSONObject::class.java) as JSONObject

    private fun currentField(): Field = QuickConversationService::class.java.getDeclaredField("current").apply { isAccessible = true }

    private fun attachedQuickWindow(): Boolean {
        val value = (currentField().get(null) as WeakReference<*>).get() ?: return false
        return QuickConversationService::class.java.getDeclaredField("attached").apply { isAccessible = true }.getBoolean(value)
    }

    /** Owns only this literal test View; never starts Quick, attaches its host, or reads a message. */
    private class QuickFixture private constructor(val service: QuickConversationService, val root: LinearLayout,
        private val manager: WindowManager, private val params: WindowManager.LayoutParams,
        private val field: Field, private val previous: Any, val clicks: AtomicInteger, private val touchEvents: JSONArray) {
        private var flags = params.flags
        private val windowAlpha = params.alpha
        private val viewAlpha = root.alpha
        private var closed = false
        private var added = false

        fun ownsBinding(): Boolean = (field.get(null) as WeakReference<*>).get() === service

        fun snapshot(): JSONObject = JSONObject().put("owns_binding", ownsBinding()).put("attached", root.isAttachedToWindow)
            .put("flags", params.flags).put("window_alpha", params.alpha).put("view_alpha", root.alpha)
            .put("bounds", rectSnapshot(viewBounds(root))).put("clicks", clicks.get())
            .put("touch_events", JSONArray(touchEvents.toString()))

        fun verifyCovers(target: Rect) {
            check(ownsBinding() && root.isAttachedToWindow)
            val location = IntArray(2)
            root.getLocationOnScreen(location)
            check(Rect(location[0], location[1], location[0] + root.width, location[1] + root.height)
                .contains(target.centerX(), target.centerY())) { "test_overlay_did_not_cover_fixture_target" }
        }

        fun verifyRestored() {
            check(ownsBinding() && root.isAttachedToWindow && root.alpha == viewAlpha && params.alpha == windowAlpha && params.flags == flags) {
                "fixture_quick_restore owns=${ownsBinding()} attached=${root.isAttachedToWindow} " +
                    "view_alpha=${root.alpha} expected_view_alpha=$viewAlpha window_alpha=${params.alpha} " +
                    "expected_window_alpha=$windowAlpha flags=${params.flags} expected_flags=$flags"
            }
        }

        fun close() {
            if (closed) return
            closed = true
            QuickConversationService::class.java.getDeclaredField("attached").apply { isAccessible = true }.setBoolean(service, false)
            try {
                if (added) { added = false; manager.removeViewImmediate(root) }
            } finally { if (ownsBinding()) field.set(null, previous) }
        }

        companion object {
            fun bind(activity: Activity, target: Rect): QuickFixture {
                check(Settings.canDrawOverlays(activity) && !attachedQuickWindow())
                val field = currentField()
                val previous = checkNotNull(field.get(null))
                val service = QuickConversationService()
                val manager = activity.applicationContext.getSystemService(WindowManager::class.java)
                val clicks = AtomicInteger()
                val touchEvents = JSONArray()
                val liveParams = AtomicReference<WindowManager.LayoutParams>()
                val root = object : LinearLayout(activity) {
                    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
                        if (event.actionMasked in setOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL) &&
                            touchEvents.length() < 32) {
                            val window = liveParams.get()
                            touchEvents.put(JSONObject().put("action_masked", event.actionMasked)
                                .put("event_uptime_ms", event.eventTime).put("event_down_uptime_ms", event.downTime)
                                .put("received_uptime_ms", SystemClock.uptimeMillis()).put("raw_x_px", event.rawX)
                                .put("raw_y_px", event.rawY).put("event_flags", event.flags)
                                .put("window_flags", window?.flags).put("window_alpha", window?.alpha).put("view_alpha", alpha)
                                .put("fixture_only", true))
                        }
                        return super.dispatchTouchEvent(event)
                    }
                }.apply {
                    setBackgroundColor(Color.BLUE)
                    setOnClickListener { clicks.incrementAndGet() }
                }
                val params = WindowManager.LayoutParams(target.width(), target.height(), WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                        WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT).apply {
                    gravity = Gravity.TOP or Gravity.LEFT
                    x = target.left; y = target.top
                }
                liveParams.set(params)
                fun set(name: String, value: Any) = QuickConversationService::class.java.getDeclaredField(name)
                    .apply { isAccessible = true }.set(service, value)
                set("manager", manager); set("root", root); set("layout", params)
                val fixture = QuickFixture(service, root, manager, params, field, previous, clicks, touchEvents)
                try {
                    manager.addView(root, params)
                    fixture.added = true
                    // ViewRoot adds FLAG_HARDWARE_ACCELERATED on attach; restore must match the live window.
                    fixture.flags = params.flags
                    set("attached", true)
                    field.set(null, WeakReference(service))
                    return fixture
                } catch (failure: Throwable) { fixture.close(); throw failure }
            }
        }
    }
}
