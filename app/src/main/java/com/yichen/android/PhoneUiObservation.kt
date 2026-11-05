package com.yichen.android

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.graphics.Rect
import android.hardware.display.DisplayManager
import android.os.SystemClock
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import java.security.MessageDigest
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

/** These scope values are supplied by the process-owned port, never by model arguments. */
internal data class PhoneUiScope(val owner: String, val session: String, val runId: String, val generation: Long)

internal class PhoneUiFailure(val code: String) : Exception(code)

/** Bounded, request-only snapshots. No events, background scans, node text logs or durable cache. */
internal class PhoneUiObservation(private val service: AccessibilityService) {
    companion object {
        const val TTL_MILLIS = 120_000L
        private const val MAX_SCAN_NODES = 384
        private const val MAX_DEPTH = 24
        private const val MAX_OUTPUT_NODES = 64
        private const val MAX_OUTPUT_BYTES = 24 * 1024
        val ACTIONS = setOf("click", "focus", "scroll_forward", "scroll_backward", "input_text")
    }

    private data class Record(val path: String, val node: AccessibilityNodeInfo, val signature: String,
        val role: String, val label: String, val bounds: Rect, val actions: List<String>)
    private class Capture(val window: JSONObject, val windowKey: String, val records: List<Record>,
        val owned: List<AccessibilityNodeInfo>, val guard: String, val semanticGuard: String,
        val root: AccessibilityNodeInfo) : AutoCloseable {
        override fun close() { owned.forEach { it.recycle() } }
    }
    private data class StoredTarget(val path: String, val signature: String, val node: AccessibilityNodeInfo)
    private data class Snapshot(val scope: PhoneUiScope, val epoch: Long, val expiresAt: Long,
        val windowKey: String, val guard: String, val semanticGuard: String, val targets: Map<String, StoredTarget>) {
        fun close(except: AccessibilityNodeInfo? = null) {
            targets.values.forEach { if (it.node !== except) it.node.recycle() }
        }
    }
    internal class Reference internal constructor(internal val scope: PhoneUiScope, internal val epoch: Long,
        internal val expiresAt: Long, internal val windowKey: String, internal val guard: String, internal val semanticGuard: String,
        internal val path: String, internal val signature: String, internal val original: AccessibilityNodeInfo) : AutoCloseable {
        override fun close() { original.recycle() }
    }
    internal class Located internal constructor(val node: AccessibilityNodeInfo, val root: AccessibilityNodeInfo,
        val packageName: String, private val dispose: () -> Unit) : AutoCloseable {
        override fun close() = dispose()
    }
    private val snapshots = LinkedHashMap<String, Snapshot>()
    private val main = Handler(Looper.getMainLooper())
    private var protectedWindowId: Int? = null

    fun invalidate() { snapshots.values.forEach { it.close() }; snapshots.clear() }

    fun recordProtectedWindow() {
        invalidate()
        protectedWindowId = -1
        runCatching {
            val windows = service.windows.orEmpty()
            try { protectedWindowId = windows.firstOrNull { it.isActive }?.id ?: -1 }
            finally { windows.forEach { it.recycle() } }
        }
    }

    fun observe(scope: PhoneUiScope, epoch: Long, active: () -> Boolean): JSONObject {
        return try {
            checkActive(active)
            capture(active).use { capture ->
                checkActive(active)
                invalidate()
                val nodes = JSONArray()
                val targets = linkedMapOf<String, StoredTarget>()
                var truncated = false
                var bytes = 0
                try {
                    for (record in capture.records) {
                        if (record.label.isBlank() && record.actions.isEmpty()) continue
                        val ref = "ui-node-" + UUID.randomUUID().toString().replace("-", "")
                        val points = record.label.codePointCount(0, record.label.length)
                        val shortLabel = record.label.substring(0, record.label.offsetByCodePoints(0, minOf(160, points)))
                        val item = JSONObject().put("node_ref", ref).put("role", record.role)
                            .put("label", shortLabel).put("bounds", JSONArray(listOf(record.bounds.left,
                                record.bounds.top, record.bounds.right, record.bounds.bottom)))
                            .put("enabled", record.node.isEnabled).put("checked", record.node.isChecked)
                            .put("focused", record.node.isFocused).put("scrollable", record.node.isScrollable)
                            .put("actions", JSONArray(record.actions))
                        val size = item.toString().toByteArray(Charsets.UTF_8).size
                        if (nodes.length() >= MAX_OUTPUT_NODES || bytes + size > MAX_OUTPUT_BYTES) { truncated = true; continue }
                        bytes += size
                        truncated = truncated || points > 160
                        nodes.put(item)
                        targets[ref] = StoredTarget(record.path, record.signature, AccessibilityNodeInfo.obtain(record.node))
                    }
                    checkActive(active)
                    val ref = "ui-snapshot-" + UUID.randomUUID().toString().replace("-", "")
                    val snapshot = Snapshot(scope, epoch, SystemClock.elapsedRealtime() + TTL_MILLIS,
                        capture.windowKey, capture.guard, capture.semanticGuard, targets)
                    snapshots[ref] = snapshot
                    main.postDelayed({ if (snapshots[ref] === snapshot) snapshots.remove(ref)?.close() }, TTL_MILLIS)
                    JSONObject().put("status", "succeeded").put("output", JSONObject().put("snapshot_ref", ref)
                        .put("window", capture.window).put("nodes", nodes).put("coverage", "bounded_visible")
                        .put("truncated", truncated).put("expires_in_ms", TTL_MILLIS))
                } catch (error: Exception) {
                    targets.values.forEach { it.node.recycle() }
                    throw error
                }
            }
        } catch (error: PhoneUiFailure) { invalidate(); YichenAccessibilityService.failure(error.code) }
        catch (_: Exception) { invalidate(); YichenAccessibilityService.failure("ui_observation_unavailable") }
    }

    fun claim(scope: PhoneUiScope, epoch: Long, snapshotRef: String, nodeRef: String): Reference {
        val snapshot = snapshots.remove(snapshotRef) ?: throw PhoneUiFailure("ui_snapshot_expired")
        try {
            if (snapshot.scope != scope || snapshot.epoch != epoch) throw PhoneUiFailure("ui_reference_scope_changed")
            if (SystemClock.elapsedRealtime() >= snapshot.expiresAt) throw PhoneUiFailure("ui_snapshot_expired")
            val target = snapshot.targets[nodeRef] ?: throw PhoneUiFailure("ui_node_unavailable")
            invalidate()
            snapshot.close(except = target.node)
            return Reference(scope, epoch, snapshot.expiresAt, snapshot.windowKey, snapshot.guard, snapshot.semanticGuard,
                target.path, target.signature, target.node)
        } catch (error: Exception) { snapshot.close(); throw error }
    }

    fun locate(reference: Reference, active: () -> Boolean, afterFocus: Boolean = false): Located {
        checkActive(active)
        if (SystemClock.elapsedRealtime() >= reference.expiresAt) throw PhoneUiFailure("ui_snapshot_expired")
        val capture = capture(active)
        try {
            if (capture.windowKey != reference.windowKey ||
                if (afterFocus) capture.semanticGuard != reference.semanticGuard else capture.guard != reference.guard)
                throw PhoneUiFailure("ui_window_changed")
            val record = capture.records.singleOrNull { it.path == reference.path } ?: throw PhoneUiFailure("ui_node_stale")
            if (!reference.original.refresh() || reference.original != record.node || record.signature != reference.signature ||
                lateSignature(reference.original, reference.path) != reference.signature)
                throw PhoneUiFailure("ui_node_stale")
            checkActive(active)
            return Located(record.node, capture.root, capture.window.getString("package_name")) { capture.close() }
        } catch (error: Exception) { capture.close(); throw error }
    }

    fun supports(node: AccessibilityNodeInfo, action: String): Boolean = action in actions(node)

    private fun checkActive(active: () -> Boolean) {
        if (!active()) throw PhoneUiFailure("identity_session_changed")
    }

    private fun capture(active: () -> Boolean): Capture {
        checkActive(active)
        if (service.serviceInfo.capabilities and AccessibilityServiceInfo.CAPABILITY_CAN_RETRIEVE_WINDOW_CONTENT == 0)
            throw PhoneUiFailure("ui_content_access_unavailable")
        val display = service.getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY)
            ?: throw PhoneUiFailure("ui_window_unavailable")
        val bounds = service.createDisplayContext(display).getSystemService(WindowManager::class.java).maximumWindowMetrics.bounds
        val windows = service.windows.orEmpty()
        val window: AccessibilityWindowInfo
        val root: AccessibilityNodeInfo
        val stack: String
        try {
            val candidates = windows.filter { it.displayId == Display.DEFAULT_DISPLAY &&
                it.type != AccessibilityWindowInfo.TYPE_INPUT_METHOD && it.type != AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY }
            window = candidates.filter { it.isActive }.maxByOrNull { it.layer }
                ?: candidates.filter { it.isFocused }.maxByOrNull { it.layer }
                ?: throw PhoneUiFailure("ui_window_unavailable")
            if (protectedWindowId == -1 || protectedWindowId == window.id) throw PhoneUiFailure("ui_protected_window")
            if (protectedWindowId != null && protectedWindowId != window.id) protectedWindowId = null
            root = window.root ?: throw PhoneUiFailure("ui_semantics_unavailable")
            stack = candidates.sortedBy { it.layer }.joinToString(",") { "${it.id}:${it.type}:${it.layer}" }
            val windowData = JSONObject().put("package_name", root.packageName?.toString().orEmpty())
                .put("window_id", window.id).put("display_id", window.displayId)
                .put("width", bounds.width()).put("height", bounds.height()).put("rotation", display.rotation)
            if (windowData.getString("package_name").isBlank() || windowData.getString("package_name").length > 255) {
                root.recycle(); throw PhoneUiFailure("ui_window_unavailable")
            }
            if (windowData.getString("package_name") == service.packageName) {
                root.recycle(); throw PhoneUiFailure("ui_host_window_protected")
            }
            return inspect(root, windowData, stack, active)
        } finally { windows.forEach { it.recycle() } }
    }

    private fun inspect(root: AccessibilityNodeInfo, window: JSONObject, stack: String, active: () -> Boolean): Capture {
        val owned = mutableListOf<AccessibilityNodeInfo>()
        val scanned = mutableListOf<Pair<String, AccessibilityNodeInfo>>()
        fun visit(node: AccessibilityNodeInfo, path: String, depth: Int) {
            owned.add(node)
            checkActive(active)
            if (owned.size > MAX_SCAN_NODES || depth > MAX_DEPTH) throw PhoneUiFailure("ui_scan_limit_reached")
            // Complete this metadata-only pass before accessing any node text or description.
            if (sensitive(node)) throw PhoneUiFailure("ui_sensitive_window")
            scanned.add(path to node)
            if (node.childCount > MAX_SCAN_NODES) throw PhoneUiFailure("ui_scan_limit_reached")
            for (index in 0 until node.childCount) {
                val child = node.getChild(index) ?: throw PhoneUiFailure("ui_node_stale")
                visit(child, "$path/$index", depth + 1)
            }
        }
        try {
            visit(root, "0", 0)
            var contentBudget = 16 * 1024
            val records = mutableListOf<Record>()
            for ((path, node) in scanned) {
                if (!node.isVisibleToUser) continue
                checkActive(active)
                val rect = Rect().also { node.getBoundsInScreen(it) }
                if (rect.isEmpty || rect.right <= 0 || rect.bottom <= 0 || rect.left >= window.getInt("width") ||
                    rect.top >= window.getInt("height")) continue
                fun field(value: CharSequence?): String {
                    if (value == null) return ""
                    if (value.length > 4096 || value.length > contentBudget) throw PhoneUiFailure("ui_content_limit_reached")
                    contentBudget -= value.length
                    return value.toString()
                }
                val role = field(node.className).substringAfterLast('.').take(64)
                val viewId = field(node.viewIdResourceName)
                val hint = field(node.hintText)
                val description = field(node.contentDescription)
                // Ordinary editable values remain private; only their metadata identifies the field.
                val text = if (node.isEditable) "" else field(node.text)
                val label = description.ifBlank { hint.ifBlank { text } }
                val actions = actions(node)
                val signature = digest(JSONArray(listOf(path, role, viewId, hint, description, text,
                    node.isEnabled, node.isChecked, node.isScrollable, node.isEditable, actions.filter { it != "focus" })).toString())
                records.add(Record(path, node, signature, role, label, rect, actions))
            }
            val key = window.toString() + ":" + stack
            val semanticGuard = digest(records.joinToString("|") { it.path + ":" + it.signature })
            val guard = digest(records.joinToString("|") { it.path + ":" + it.signature + ":" +
                listOf(it.bounds.left, it.bounds.top, it.bounds.right, it.bounds.bottom).joinToString(",") })
            checkActive(active)
            return Capture(window, key, records, owned, guard, semanticGuard, root)
        } catch (error: Exception) { owned.forEach { it.recycle() }; throw error }
    }

    private fun sensitive(node: AccessibilityNodeInfo): Boolean {
        if (node.isPassword || node.isAccessibilityDataSensitive) return true
        val kind = node.inputType and InputType.TYPE_MASK_CLASS
        val variation = node.inputType and InputType.TYPE_MASK_VARIATION
        if (kind == InputType.TYPE_CLASS_TEXT && variation in setOf(InputType.TYPE_TEXT_VARIATION_PASSWORD,
                InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD, InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD) ||
            kind == InputType.TYPE_CLASS_NUMBER && variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD) return true
        return node.isEditable && listOf(node.hintText, node.viewIdResourceName).any { PhoneInputFieldPolicy.sensitiveLabel(it) }
    }

    private fun lateSignature(node: AccessibilityNodeInfo, path: String): String {
        if (sensitive(node)) throw PhoneUiFailure("ui_sensitive_window")
        fun field(value: CharSequence?): String {
            if (value != null && value.length > 4096) throw PhoneUiFailure("ui_content_limit_reached")
            return value?.toString().orEmpty()
        }
        return digest(JSONArray(listOf(path, field(node.className).substringAfterLast('.').take(64),
            field(node.viewIdResourceName), field(node.hintText), field(node.contentDescription),
            if (node.isEditable) "" else field(node.text), node.isEnabled, node.isChecked,
            node.isScrollable, node.isEditable, actions(node).filter { it != "focus" })).toString())
    }

    private fun actions(node: AccessibilityNodeInfo): List<String> {
        if (!node.isEnabled || !node.isVisibleToUser) return emptyList()
        val offered = node.actionList.map { it.id }.toSet()
        return buildList {
            if (AccessibilityNodeInfo.ACTION_CLICK in offered) add("click")
            if (AccessibilityNodeInfo.ACTION_FOCUS in offered && node.isFocusable) add("focus")
            if (AccessibilityNodeInfo.ACTION_SCROLL_FORWARD in offered) add("scroll_forward")
            if (AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD in offered) add("scroll_backward")
            if (node.isEditable && (node.isFocused || AccessibilityNodeInfo.ACTION_FOCUS in offered)) add("input_text")
        }
    }

    private fun digest(value: String): String = MessageDigest.getInstance("SHA-256")
        .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it.toInt() and 255) }
}
