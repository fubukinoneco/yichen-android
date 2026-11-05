package com.yichen.android

import android.app.Instrumentation
import android.app.UiAutomation
import android.accessibilityservice.AccessibilityServiceInfo
import android.graphics.Rect
import android.os.SystemClock
import android.view.Display
import android.view.accessibility.AccessibilityWindowInfo
import org.json.JSONObject

/** OS-only readiness predicate. Never calls/retries a product observation or action. */
internal object FixtureWindowReadiness {
    fun await(instrumentation: Instrumentation, deadline: Long): JSONObject {
        val expected = instrumentation.context.packageName
        check(expected == "com.yichen.android.test") { "phone_ui_fixture.fixed_package_required" }
        val automation = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val info = checkNotNull(automation.serviceInfo)
        val originalFlags = info.flags
        val needsWindowFlag = originalFlags and AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS == 0
        var samples = 0
        try {
            if (needsWindowFlag) {
                info.flags = originalFlags or AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                automation.serviceInfo = info
            }
            while (SystemClock.elapsedRealtime() < deadline) {
                val windows = automation.windows.orEmpty()
                try {
                    check(windows.size <= 32) { "phone_ui_fixture.window_stack_unbounded" }
                    for (window in windows) {
                        if (window.displayId != Display.DEFAULT_DISPLAY || window.type != AccessibilityWindowInfo.TYPE_APPLICATION ||
                            (!window.isActive && !window.isFocused)) continue
                        val root = window.root ?: continue
                        try {
                            val bounds = Rect().also { window.getBoundsInScreen(it) }
                            if (root.packageName?.toString() == expected && !bounds.isEmpty) {
                                return JSONObject().put("package_name", expected).put("window_id", window.id)
                                    .put("display_id", window.displayId).put("active", window.isActive).put("focused", window.isFocused)
                                    .put("bounds_nonempty", true).put("samples", ++samples).put("read_only", true)
                            }
                        } finally { root.recycle() }
                    }
                } finally { windows.forEach { it.recycle() } }
                samples++
                SystemClock.sleep(25)
            }
            error("phone_ui_fixture.os_window_not_ready_before_existing_deadline")
        } finally {
            if (needsWindowFlag) { info.flags = originalFlags; automation.serviceInfo = info }
        }
    }
}
