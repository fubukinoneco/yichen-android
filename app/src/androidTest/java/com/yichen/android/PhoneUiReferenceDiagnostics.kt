package com.yichen.android

import android.app.Instrumentation
import android.app.UiAutomation
import android.accessibilityservice.AccessibilityServiceInfo
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import java.lang.ref.WeakReference
import java.util.concurrent.atomic.AtomicBoolean
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

/** Test metadata only. Never invokes capture/claim/locate or reads a node body. */
internal object PhoneUiReferenceDiagnostics {
    internal data class Cached(val windowKey: String, val guard: String, val semanticGuard: String,
        val windowId: Int, val stack: JSONArray)

    fun cached(instrumentation: Instrumentation, snapshotRef: String): Cached {
        var result: Cached? = null
        instrumentation.runOnMainSync {
            fun field(target: Any, name: String): Any = target.javaClass.getDeclaredField(name)
                .apply { isAccessible = true }.get(target) ?: error("phone_ui_diag.cache_field_absent")
            val current = YichenAccessibilityService::class.java.getDeclaredField("current")
                .apply { isAccessible = true }.get(null) as? WeakReference<*>
            val service = current?.get() ?: error("phone_ui_diag.real_service_absent")
            val observations = field(service, "uiObservations")
            val snapshots = field(observations, "snapshots") as? Map<*, *> ?: error("phone_ui_diag.cache_missing")
            val snapshot = snapshots[snapshotRef] ?: error("phone_ui_diag.exact_snapshot_missing")
            val key = field(snapshot, "windowKey") as String
            check(key.length <= 6144) { "phone_ui_diag.window_key_unbounded" }
            val parser = JSONTokener(key)
            val window = parser.nextValue() as? JSONObject ?: error("phone_ui_diag.window_metadata_invalid")
            check(window.getString("package_name") == "com.yichen.android.test") { "phone_ui_diag.fixed_fixture_only" }
            check(parser.nextClean() == ':') { "phone_ui_diag.stack_separator_missing" }
            val stackText = buildString { while (parser.more()) append(parser.next()) }
            check(stackText.matches(Regex("-?[0-9]+:[0-9]+:-?[0-9]+(,-?[0-9]+:[0-9]+:-?[0-9]+)*")))
            val rows = stackText.split(",")
            check(rows.size <= 32) { "phone_ui_diag.stack_unbounded" }
            val stack = JSONArray()
            rows.forEach { row ->
                val values = row.split(":").map { it.toInt() }
                stack.put(JSONObject().put("id", values[0]).put("type", values[1]).put("layer", values[2]))
            }
            val guard = field(snapshot, "guard") as String
            val semantics = field(snapshot, "semanticGuard") as String
            check(guard.matches(Regex("[a-f0-9]{64}")) && semantics.matches(Regex("[a-f0-9]{64}")))
            result = Cached(key, guard, semantics, window.getInt("window_id"), stack)
        }
        return checkNotNull(result)
    }

    fun difference(first: Cached, second: Cached, firstReferenceConsumedByAction: Boolean = false): JSONObject = JSONObject()
        .put("source", "copied_original_observe_cache_not_failed_locate_capture")
        .put("window_key_changed", first.windowKey != second.windowKey)
        .put("guard_changed", first.guard != second.guard)
        .put("semantic_guard_changed", first.semanticGuard != second.semanticGuard)
        .put("geometry_only_guard_change", first.semanticGuard == second.semanticGuard && first.guard != second.guard)
        .put("first_window_id", first.windowId).put("second_window_id", second.windowId)
        .put("first_stack", first.stack).put("second_stack", second.stack)
        .put("first_reference_invalidated_by_second_observe_as_designed", !firstReferenceConsumedByAction)
        .put("first_reference_consumed_by_original_action", firstReferenceConsumedByAction)
        .put("failed_action_capture_claimed", false)

    class WindowEvents(instrumentation: Instrumentation) : AutoCloseable {
        private val automation = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        private val info = checkNotNull(automation.serviceInfo)
        private val originalFlags = info.flags
        private val originalTypes = info.eventTypes
        private val active = AtomicBoolean(true)
        private val events = mutableListOf<JSONObject>()
        private var dropped = 0
        init {
            try {
                info.flags = originalFlags or AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                info.eventTypes = originalTypes or AccessibilityEvent.TYPE_WINDOWS_CHANGED
                automation.serviceInfo = info
                automation.setOnAccessibilityEventListener { event ->
                    if (active.get() && event.eventType == AccessibilityEvent.TYPE_WINDOWS_CHANGED) synchronized(events) {
                        if (events.size < 64) events.add(JSONObject().put("event_uptime_ms", event.eventTime)
                            .put("received_uptime_ms", SystemClock.uptimeMillis()).put("window_id", event.windowId)
                            .put("window_changes", event.windowChanges))
                        else dropped++
                    }
                }
            } catch (error: Throwable) { close(); throw error }
        }
        fun metadata(): JSONObject = synchronized(events) {
            JSONObject().put("source", "actual_os_windows_changed_events_not_product_capture")
                .put("events", JSONArray(events)).put("dropped_events", dropped).put("content_recorded", false)
        }
        override fun close() {
            active.set(false)
            try { automation.setOnAccessibilityEventListener(null) }
            finally { info.flags = originalFlags; info.eventTypes = originalTypes; automation.serviceInfo = info }
        }
    }
}
