package com.yichen.android

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.accessibilityservice.InputMethod
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.hardware.display.DisplayManager
import android.os.Handler
import android.os.Build
import android.os.Looper
import android.os.SystemClock
import android.util.Base64
import android.view.Display
import android.view.WindowManager
import android.view.ViewConfiguration
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import java.io.ByteArrayOutputStream
import java.lang.ref.WeakReference
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONObject

/** No event collection. Only an authenticated executor request may invoke an operation or bounded UI read. */
class YichenAccessibilityService : AccessibilityService() {
    companion object {
        @Volatile private var current = WeakReference<YichenAccessibilityService>(null)
        private val serviceEpochs = AtomicLong(0)
        private val physicalOperation = AtomicReference<OperationSlot?>()
        private enum class Phase {
            ADMITTED, WINDOW_WAITING, SCREENSHOT_SUBMITTED, SCREENSHOT_BUFFER_RECEIVED, SCREENSHOT_WORKER_HOLDS_BUFFER,
            GESTURE_SUBMITTED, GESTURE_ACCEPTED, GLOBAL_ACTION_SUBMITTED, INPUT_TEXT_SUBMITTED,
            UI_ACTION_SUBMITTED, UI_FOCUS_WAITING, UI_OBSERVATION_WAITING
        }
        private class OperationSlot(val operation: String, val serviceEpoch: Long,
            val authorized: () -> Boolean, val deadline: Long) {
            val token = Any()
            val done = AtomicBoolean(false)
            val physicalReleased = AtomicBoolean(false)
            val callbackAccepted = AtomicBoolean(false)
            @Volatile var phase = Phase.ADMITTED
            @Volatile var logicalTimedOut = false
        }
        internal fun connected(): Boolean = current.get()?.serviceAlive == true
        internal fun invalidateUiReferences() { Handler(Looper.getMainLooper()).post { current.get()?.uiObservations?.invalidate() } }
        internal fun diagnosticSnapshot(): JSONObject = physicalSnapshot(physicalOperation.get())
        private fun physicalSnapshot(slot: OperationSlot?): JSONObject {
            val service = current.get()
            val snapshot = JSONObject().put("service_connected", service?.serviceAlive == true)
                .put("physical_slot_active", slot != null && physicalOperation.get() === slot)
            if (slot == null) return snapshot.put("physical_phase", "idle")
            val operation = slot.operation.takeIf { it in setOf("screenshot", "tap", "swipe", "back", "home", "recents", "input_text", "ui_observe", "ui_action") }
                ?: "unsupported"
            return snapshot.put("operation", operation).put("physical_phase", slot.phase.name.lowercase())
                .put("same_service_epoch", service?.serviceAlive == true && service.serviceEpoch == slot.serviceEpoch)
                .put("authorization_current", slot.authorized()).put("logical_timed_out", slot.logicalTimedOut)
                .put("logical_completed", slot.done.get()).put("physical_release_confirmed", slot.physicalReleased.get())
                .put("deadline_remaining_ms", maxOf(0L, slot.deadline - SystemClock.elapsedRealtime()))
        }
        private fun recordPhysical(event: String, slot: OperationSlot? = physicalOperation.get(), code: String = "") {
            val snapshot = physicalSnapshot(slot)
            if (code.isNotEmpty()) snapshot.put("error_code", code)
            MobileDiagnosticLog.record("device.control.$event", snapshot.toString())
        }
        internal fun request(operation: String, arguments: JSONObject, active: () -> Boolean, scope: PhoneUiScope? = null,
            complete: (JSONObject) -> Unit) {
            Handler(Looper.getMainLooper()).post {
                val service = current.get()
                if (service == null || !service.serviceAlive) complete(failure("accessibility_not_enabled"))
                else service.execute(operation, arguments, active, scope, complete)
            }
        }
        internal fun failure(code: String, uncertain: Boolean = false): JSONObject = JSONObject()
            .put("status", if (uncertain) "uncertain" else "failed").put("error_code", code)
    }
    @Volatile private var serviceAlive = false
    @Volatile private var serviceEpoch = 0L
    private val main = Handler(Looper.getMainLooper())
    private val uiObservations = PhoneUiObservation(this)
    private val screenshotWorker = ThreadPoolExecutor(1, 1, 30L, TimeUnit.SECONDS,
        ArrayBlockingQueue<Runnable>(1), { task -> Thread(task, "Yichen-screenshot").apply { isDaemon = true } },
        ThreadPoolExecutor.AbortPolicy()).apply { allowCoreThreadTimeOut(true) }

    override fun onServiceConnected() {
        serviceEpoch = serviceEpochs.incrementAndGet()
        serviceAlive = true; current = WeakReference(this)
        recordPhysical("connected")
    }
    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
    override fun onInterrupt() = Unit
    override fun onCreateInputMethod(): InputMethod = InputMethod(this)
    override fun onUnbind(intent: Intent?): Boolean {
        serviceAlive = false
        uiObservations.invalidate()
        if (current.get() === this) current.clear()
        recordPhysical("unbound")
        return super.onUnbind(intent)
    }
    override fun onDestroy() {
        serviceAlive = false
        uiObservations.invalidate()
        if (current.get() === this) current.clear()
        // Accepted buffers still need worker cleanup; interruption cannot prove the physical request has ended.
        screenshotWorker.shutdown()
        recordPhysical("destroyed")
        super.onDestroy()
    }

    private fun execute(operation: String, arguments: JSONObject, active: () -> Boolean, scope: PhoneUiScope?,
        complete: (JSONObject) -> Unit) {
        val enteringEpoch = serviceEpoch
        val isActive = {
            try { serviceAlive && current.get() === this && serviceEpoch == enteringEpoch && active() }
            catch (_: Exception) { false }
        }
        if (!isActive()) { complete(failure("identity_session_changed")); return }
        val observeAfter = operation == "ui_action" || arguments.optBoolean("observe_after", false)
        if ((operation == "ui_observe" || observeAfter) && scope == null) {
            complete(failure("ui_reference_scope_changed")); return
        }
        val deadline = SystemClock.elapsedRealtime() + 4000L
        val slot = OperationSlot(operation, enteringEpoch, isActive, deadline)
        if (!physicalOperation.compareAndSet(null, slot)) {
            val held = physicalOperation.get()
            recordPhysical("busy", held)
            complete(failure(if (held?.done?.get() == true) "device_operation_physical_unconfirmed" else "device_operation_busy"))
            return
        }
        val done = slot.done
        val uiActive = { !done.get() && SystemClock.elapsedRealtime() < deadline && isActive() }
        recordPhysical("admitted", slot)
        fun phase(value: Phase) {
            if (physicalOperation.get()?.token === slot.token && !slot.physicalReleased.get()) {
                slot.phase = value
                recordPhysical("phase", slot)
            }
        }
        var dispatched = false
        var restoreQuickWindow: (() -> Unit)? = null
        var uiReference: PhoneUiObservation.Reference? = null
        var uiLocated: PhoneUiObservation.Located? = null
        var pendingActionReceipt: JSONObject? = null
        fun closeUiReferences() {
            uiLocated?.close(); uiLocated = null
            uiReference?.close(); uiReference = null
        }
        lateinit var timeout: Runnable
        fun restoreWindow(): Boolean {
            val restore = restoreQuickWindow ?: return true
            restoreQuickWindow = null
            return try { restore(); true } catch (_: Exception) { false }
        }
        fun withoutVisualWindows(action: (() -> Unit, () -> Boolean) -> Unit) {
            QuickConversationService.withoutWindow { restoreQuick, quickUnobstructed ->
                restoreQuickWindow = restoreQuick
                MobilePetOverlay.withoutWindow { restorePet, petUnobstructed ->
                    action({ try { restorePet() } finally { restoreQuick() } },
                        { quickUnobstructed() && petUnobstructed() })
                }
            }
        }
        fun completeLogical(result: JSONObject, restored: Boolean = true) {
            if (done.compareAndSet(false, true)) {
                closeUiReferences()
                main.removeCallbacks(timeout)
                val output = if (!restored) failure("quick_window_restore_failed", dispatched)
                    else if (isActive()) result else failure("identity_session_changed", dispatched)
                recordPhysical("logical_completed", slot, output.optString("error_code"))
                complete(output)
            }
        }
        fun combined(action: JSONObject, observation: JSONObject): JSONObject = JSONObject().put("status", "succeeded")
            .put("output", JSONObject().put("operation", operation).put("action_result", action)
                .put("observation", observation).put("retry_allowed", false))
        fun retire(result: JSONObject) {
            val deliver = Runnable {
                val restored = restoreWindow()
                if (slot.physicalReleased.compareAndSet(false, true)) {
                    // Only the entity owned by this callback/worker can retire its slot.
                    physicalOperation.compareAndSet(slot, null)
                    recordPhysical("physical_completed", slot)
                }
                completeLogical(result, restored)
            }
            if (Looper.myLooper() == Looper.getMainLooper()) deliver.run() else main.post(deliver)
        }
        fun finish(result: JSONObject) {
            val deliver = Runnable {
                if (observeAfter && dispatched && result.optString("status") != "uncertain" && !done.get()) {
                    pendingActionReceipt = result
                    phase(Phase.UI_OBSERVATION_WAITING)
                    main.postDelayed({
                        if (!done.get()) {
                            val observation = if (!isActive()) failure("identity_session_changed")
                                else uiObservations.observe(requireNotNull(scope), enteringEpoch, uiActive)
                            retire(combined(result, observation))
                        }
                    }, 180L)
                } else retire(result)
            }
            if (Looper.myLooper() == Looper.getMainLooper()) deliver.run() else main.post(deliver)
        }
        fun unavailable(result: JSONObject) {
            if (slot.phase in setOf(Phase.SCREENSHOT_SUBMITTED, Phase.SCREENSHOT_BUFFER_RECEIVED,
                    Phase.SCREENSHOT_WORKER_HOLDS_BUFFER, Phase.GESTURE_SUBMITTED,
                    Phase.GESTURE_ACCEPTED, Phase.GLOBAL_ACTION_SUBMITTED, Phase.INPUT_TEXT_SUBMITTED, Phase.UI_ACTION_SUBMITTED)) {
                // Entering a system API and throwing is not an explicit non-acceptance receipt.
                recordPhysical("submission_unconfirmed", slot, result.optString("error_code"))
                completeLogical(result)
            } else finish(result)
        }
        timeout = Runnable {
            val knownAction = pendingActionReceipt
            if (knownAction != null) {
                retire(combined(knownAction, failure("ui_observation_timed_out")))
                return@Runnable
            }
            if (slot.phase == Phase.UI_FOCUS_WAITING) {
                retire(failure("device_operation_timed_out", true))
                return@Runnable
            }
            if (slot.phase == Phase.ADMITTED || slot.phase == Phase.WINDOW_WAITING) restoreWindow()
            if (done.compareAndSet(false, true)) {
                slot.logicalTimedOut = true
                recordPhysical("logical_timeout", slot, "device_operation_timed_out")
                complete(failure("device_operation_timed_out", dispatched))
            }
            // Retain the physical-operation lease until the actual system callback.
        }
        main.postDelayed(timeout, 4000)
        try {
            when (operation) {
                "ui_observe" -> {
                    phase(Phase.WINDOW_WAITING)
                    withoutVisualWindows { restore, unobstructed ->
                        restoreQuickWindow = restore
                        if (done.get() || !isActive()) { finish(failure("identity_session_changed")); return@withoutVisualWindows }
                        if (!unobstructed()) { finish(failure("quick_window_changed")); return@withoutVisualWindows }
                        finish(uiObservations.observe(requireNotNull(scope), enteringEpoch, uiActive))
                    }
                }
                "ui_action" -> {
                    phase(Phase.WINDOW_WAITING)
                    withoutVisualWindows { restore, unobstructed ->
                        restoreQuickWindow = restore
                        if (done.get() || !isActive()) { finish(failure("identity_session_changed")); return@withoutVisualWindows }
                        if (!unobstructed()) { finish(failure("quick_window_changed")); return@withoutVisualWindows }
                        val action = arguments.getString("action")
                        var focusRequested = false
                        fun uiSuccess(input: Boolean = false): JSONObject {
                            val output = JSONObject().put("operation", "ui_action").put("action", action)
                                .put("system_accepted", true).put("field_content_verified", false)
                                .put("focus_requested", focusRequested).put("implicit_submission", false).put("clipboard_used", false)
                            if (input) output.put("request_status", "request_dispatched")
                                .put("requested_codepoints", arguments.getString("text").codePointCount(0, arguments.getString("text").length))
                            return JSONObject().put("status", "succeeded").put("output", output)
                        }
                        fun insertText() {
                            if (done.get() || !isActive() || !unobstructed()) {
                                finish(failure("input_field_changed", dispatched)); return
                            }
                            try {
                                uiLocated?.close(); uiLocated = null
                                val located = uiObservations.locate(requireNotNull(uiReference), uiActive, afterFocus = focusRequested).also { uiLocated = it }
                                val focused = located.root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                                val sameTarget = try { focused == located.node && located.node.isFocused } finally { focused?.recycle() }
                                if (!sameTarget) { finish(failure("input_field_changed", dispatched)); return }
                                val method = inputMethod
                                val editor = method?.currentInputEditorInfo
                                val connection = method?.currentInputConnection
                                if (method == null || !method.currentInputStarted || editor == null || connection == null) {
                                    finish(failure("input_field_unavailable", dispatched)); return
                                }
                                val denied = PhoneInputFieldPolicy.denial(editor)
                                if (denied != null) { finish(failure(denied, dispatched)); return }
                                if (editor.packageName != located.packageName || !isActive() || !method.currentInputStarted ||
                                    method.currentInputEditorInfo !== editor) { finish(failure("input_field_changed", dispatched)); return }
                                dispatched = true
                                phase(Phase.INPUT_TEXT_SUBMITTED)
                                connection.commitText(validatedPhoneInputText(arguments.getString("text")), 1, null)
                                finish(uiSuccess(input = true))
                            } catch (error: PhoneUiFailure) { finish(failure(error.code, dispatched)) }
                            catch (_: Exception) { unavailable(failure("text_input_dispatch_unconfirmed", dispatched)) }
                        }
                        try {
                            uiReference = uiObservations.claim(requireNotNull(scope), enteringEpoch,
                                arguments.getString("snapshot_ref"), arguments.getString("node_ref"))
                            val located = uiObservations.locate(requireNotNull(uiReference), uiActive).also { uiLocated = it }
                            if (!uiObservations.supports(located.node, action)) {
                                finish(failure("ui_action_unsupported")); return@withoutVisualWindows
                            }
                            if (action == "input_text" && located.node.isFocused) { insertText(); return@withoutVisualWindows }
                            val actionId = when (action) {
                                "click" -> AccessibilityNodeInfo.ACTION_CLICK
                                "focus", "input_text" -> AccessibilityNodeInfo.ACTION_FOCUS
                                "scroll_forward" -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                                else -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                            }
                            if (!isActive() || !unobstructed()) { finish(failure("identity_session_changed")); return@withoutVisualWindows }
                            dispatched = true
                            phase(Phase.UI_ACTION_SUBMITTED)
                            val accepted = located.node.performAction(actionId)
                            if (!accepted) {
                                // A false receipt never authorizes a second coordinate action.
                                finish(failure("ui_action_not_accepted")); return@withoutVisualWindows
                            }
                            if (action == "input_text") {
                                focusRequested = true
                                phase(Phase.UI_FOCUS_WAITING)
                                main.postDelayed({ insertText() }, 180L)
                            } else finish(uiSuccess())
                        } catch (error: PhoneUiFailure) { finish(failure(error.code, dispatched)) }
                        catch (_: Exception) { unavailable(failure("ui_action_dispatch_unconfirmed", dispatched)) }
                    }
                }
                "screenshot" -> {
                    if (!isActive()) { finish(failure("identity_session_changed")); return }
                    val acceptedBuffer = AtomicReference<android.hardware.HardwareBuffer?>()
                    phase(Phase.WINDOW_WAITING)
                    withoutVisualWindows { restore, unobstructed ->
                    restoreQuickWindow = restore
                    if (done.get() || SystemClock.elapsedRealtime() >= deadline || !isActive()) {
                        finish(failure("device_operation_timed_out")); return@withoutVisualWindows
                    }
                    if (!unobstructed()) { finish(failure("quick_window_changed")); return@withoutVisualWindows }
                    phase(Phase.SCREENSHOT_SUBMITTED)
                    try { takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
                        override fun onSuccess(result: ScreenshotResult) {
                            if (!slot.callbackAccepted.compareAndSet(false, true)) {
                                if (acceptedBuffer.get() !== result.hardwareBuffer) result.hardwareBuffer.close()
                                return
                            }
                            acceptedBuffer.set(result.hardwareBuffer)
                            phase(Phase.SCREENSHOT_BUFFER_RECEIVED)
                            try {
                                screenshotWorker.execute {
                                    phase(Phase.SCREENSHOT_WORKER_HOLDS_BUFFER)
                                    val output = encodeScreenshot(result) {
                                        !done.get() && SystemClock.elapsedRealtime() < deadline && isActive()
                                    }
                                    finish(output)
                                }
                            } catch (_: java.util.concurrent.RejectedExecutionException) {
                                recordPhysical("worker_rejected", slot, "screenshot_worker_unavailable")
                                result.hardwareBuffer.close()
                                finish(failure("screenshot_worker_unavailable"))
                            }
                        }
                        override fun onFailure(errorCode: Int) {
                            if (slot.callbackAccepted.compareAndSet(false, true)) {
                                if (errorCode == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW) uiObservations.recordProtectedWindow()
                                finish(failure("screenshot_system_denied"))
                            }
                        }
                    }) } catch (_: Exception) { unavailable(failure("screenshot_unavailable")) }
                    }
                }
                "tap", "swipe" -> {
                    uiObservations.invalidate()
                    phase(Phase.WINDOW_WAITING)
                    withoutVisualWindows { restore, unobstructed ->
                        restoreQuickWindow = restore
                        if (done.get() || SystemClock.elapsedRealtime() >= deadline || !isActive()) {
                            finish(failure("device_operation_timed_out")); return@withoutVisualWindows
                        }
                        if (!unobstructed()) { finish(failure("quick_window_changed")); return@withoutVisualWindows }
                        try {
                            val display = checkNotNull(getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY))
                            val bounds = createDisplayContext(display).getSystemService(WindowManager::class.java).maximumWindowMetrics.bounds
                            val path = Path()
                            val geometry = JSONObject().put("operation", operation).put("display_id", Display.DEFAULT_DISPLAY)
                                .put("display_width", bounds.width()).put("display_height", bounds.height())
                            val duration = if (operation == "swipe") {
                                val swipe = normalizedDefaultDisplaySwipe(arguments, bounds.width(), bounds.height(),
                                    ViewConfiguration.get(this).scaledTouchSlop.toDouble())
                                path.moveTo(swipe.start.first, swipe.start.second)
                                path.lineTo(swipe.end.first, swipe.end.second)
                                geometry.put("start_x_px", swipe.start.first).put("start_y_px", swipe.start.second)
                                    .put("end_x_px", swipe.end.first).put("end_y_px", swipe.end.second)
                                swipe.durationMillis
                            } else {
                                val (x, y) = normalizedDefaultDisplayTap(arguments.getDouble("x"), arguments.getDouble("y"),
                                    bounds.width(), bounds.height())
                                path.moveTo(x, y)
                                geometry.put("x_px", x).put("y_px", y)
                                80L
                            }
                            geometry.put("duration_ms", duration)
                            val gesture = GestureDescription.Builder().setDisplayId(Display.DEFAULT_DISPLAY)
                                .addStroke(GestureDescription.StrokeDescription(path, 0, duration)).build()
                            if (!isActive()) { finish(failure("identity_session_changed")); return@withoutVisualWindows }
                            MobileDiagnosticLog.record("device.control.gesture_geometry", geometry.toString())
                            dispatched = true
                            phase(Phase.GESTURE_SUBMITTED)
                            val accepted = dispatchGesture(gesture, object : GestureResultCallback() {
                                override fun onCompleted(gestureDescription: GestureDescription?) {
                                    if (slot.callbackAccepted.compareAndSet(false, true)) finish(success(operation))
                                }
                                override fun onCancelled(gestureDescription: GestureDescription?) {
                                    if (slot.callbackAccepted.compareAndSet(false, true)) finish(failure("gesture_cancelled", true))
                                }
                            }, main)
                            if (accepted) phase(Phase.GESTURE_ACCEPTED)
                            else if (slot.callbackAccepted.compareAndSet(false, true)) {
                                dispatched = false; finish(failure("gesture_not_accepted"))
                            }
                        } catch (error: IllegalArgumentException) {
                            unavailable(failure(if (error.message == "swipe_distance_too_short") "swipe_distance_too_short"
                                else "arguments_invalid", dispatched))
                        }
                        catch (_: Exception) { unavailable(failure("device_operation_unavailable", dispatched)) }
                    }
                }
                "input_text" -> {
                    uiObservations.invalidate()
                    if (Build.VERSION.SDK_INT < 33) { finish(failure("text_input_unsupported")); return }
                    phase(Phase.WINDOW_WAITING)
                    withoutVisualWindows { restore, unobstructed ->
                        restoreQuickWindow = restore
                        if (done.get() || SystemClock.elapsedRealtime() >= deadline || !isActive()) {
                            finish(failure("device_operation_timed_out")); return@withoutVisualWindows
                        }
                        if (!unobstructed()) { finish(failure("quick_window_changed")); return@withoutVisualWindows }
                        val text = try { validatedPhoneInputText(arguments.getString("text")) }
                        catch (_: Exception) { finish(failure("arguments_invalid")); return@withoutVisualWindows }
                        val method = inputMethod
                        val editor = method?.currentInputEditorInfo
                        val connection = method?.currentInputConnection
                        if (method == null || !method.currentInputStarted || editor == null || connection == null) {
                            finish(failure("input_field_unavailable")); return@withoutVisualWindows
                        }
                        val denied = PhoneInputFieldPolicy.denial(editor)
                        if (denied != null) { finish(failure(denied)); return@withoutVisualWindows }
                        if (!isActive() || !method.currentInputStarted || method.currentInputEditorInfo !== editor) {
                            finish(failure("input_field_changed")); return@withoutVisualWindows
                        }
                        try {
                            dispatched = true
                            phase(Phase.INPUT_TEXT_SUBMITTED)
                            connection.commitText(text, 1, null)
                            // This API is one-way: returning proves dispatch, never the editor's contents.
                            finish(JSONObject().put("status", "succeeded").put("output", JSONObject()
                                .put("operation", operation).put("request_status", "request_dispatched")
                                .put("requested_codepoints", text.codePointCount(0, text.length))
                                .put("field_content_verified", false).put("implicit_submission", false).put("clipboard_used", false)))
                        } catch (_: Exception) { unavailable(failure("text_input_dispatch_unconfirmed", true)) }
                    }
                }
                "back", "home", "recents" -> {
                    uiObservations.invalidate()
                    val action = when (operation) { "back" -> GLOBAL_ACTION_BACK; "home" -> GLOBAL_ACTION_HOME; else -> GLOBAL_ACTION_RECENTS }
                    fun perform() {
                        if (!isActive() || done.get()) { finish(failure("identity_session_changed")); return }
                        try {
                            dispatched = true
                            phase(Phase.GLOBAL_ACTION_SUBMITTED)
                            if (performGlobalAction(action)) finish(success(operation))
                            else { dispatched = false; finish(failure("global_action_not_accepted")) }
                        } catch (_: Exception) { unavailable(failure("device_operation_unavailable", dispatched)) }
                    }
                    if (observeAfter) {
                        phase(Phase.WINDOW_WAITING)
                        withoutVisualWindows { restore, unobstructed ->
                            restoreQuickWindow = restore
                            if (!unobstructed()) finish(failure("quick_window_changed")) else perform()
                        }
                    } else perform()
                }
                else -> finish(failure("operation_unsupported"))
            }
        } catch (_: Exception) { unavailable(failure("device_operation_unavailable", dispatched)) }
    }

    private fun encodeScreenshot(result: ScreenshotResult, active: () -> Boolean): JSONObject {
        val buffer = result.hardwareBuffer
        var bitmap: Bitmap? = null
        var scaled: Bitmap? = null
        return try {
            check(active())
            val hardware = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace) ?: throw IllegalStateException()
            try { bitmap = hardware.copy(Bitmap.Config.ARGB_8888, false) } finally { hardware.recycle() }
            check(active())
            val source = requireNotNull(bitmap)
            val factor = minOf(1.0, 640.0 / maxOf(source.width, source.height))
            scaled = Bitmap.createScaledBitmap(source, maxOf(1, (source.width * factor).toInt()),
                maxOf(1, (source.height * factor).toInt()), true)
            MobileDiagnosticLog.record("device.control.screenshot_geometry", JSONObject()
                .put("source_width", source.width).put("source_height", source.height)
                .put("thumbnail_width", requireNotNull(scaled).width).put("thumbnail_height", requireNotNull(scaled).height).toString())
            check(active())
            val bytes = ByteArrayOutputStream().use { stream ->
                check(requireNotNull(scaled).compress(Bitmap.CompressFormat.JPEG, 70, stream))
                stream.toByteArray()
            }
            check(active() && bytes.isNotEmpty() && bytes.size <= 256 * 1024)
            val output = JSONObject().put("resource_ref", "android-resource-" + UUID.randomUUID().toString().replace("-", ""))
                .put("display_name", "screen.jpg").put("mime_type", "image/jpeg")
                .put("size_bytes", bytes.size).put("width", requireNotNull(scaled).width)
                .put("height", requireNotNull(scaled).height).put("representation", "thumbnail")
                .put("sha256", MessageDigest.getInstance("SHA-256").digest(bytes)
                    .joinToString("") { "%02x".format(it.toInt() and 0xff) })
                .put("encoded_base64", Base64.encodeToString(bytes, Base64.NO_WRAP))
            check(active())
            JSONObject().put("status", "succeeded").put("output", output)
        } catch (_: Exception) { failure("screenshot_unavailable") }
        catch (_: OutOfMemoryError) { failure("screenshot_memory_unavailable") }
        finally {
            if (scaled !== bitmap) scaled?.recycle()
            bitmap?.recycle(); buffer.close()
        }
    }
    private fun success(operation: String) = JSONObject().put("status", "succeeded")
        .put("output", JSONObject().put("operation", operation).put("system_completed", true))
}
