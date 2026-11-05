package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Rect
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import com.chaquo.python.Python

/** Navigation evidence only: no form edits, model tests, permissions or destructive commands. */
internal object UiReleasePageScanProbe {
    fun verify(activity: MainActivity, test: Instrumentation, report: JSONObject, evidence: File,
        more: Boolean = false, recheck: Boolean = false) {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            test.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun field(name: String) = MainActivity::class.java.getDeclaredField(name).apply { isAccessible = true }
        fun views(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { views(view.getChildAt(it)) } else emptyList()
        fun visible(view: View) = view.isShown && view.getGlobalVisibleRect(Rect())
        fun route(): String = (field("navigation").get(activity) as List<*>).lastOrNull().toString()
        val result = JSONObject().put("editing_buttons_verified", false).put("navigation_only", true)
        val pages = JSONArray()
        result.put("pages", pages)
        report.put("page_scan", result)
        val owner = main { checkNotNull(field("owner").get(activity)) }
        val currentIdentity = owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }
        val deadline = SystemClock.elapsedRealtime() + 20000
        while (!main { (currentIdentity.invoke(owner) as JSONObject).let { it.optBoolean("authenticated") && it.optBoolean("formal_ready") && !it.optBoolean("native_identity_unknown") } }) {
            if (SystemClock.elapsedRealtime() >= deadline) {
                result.put("requires_user_login", true)
                error("identity_not_ready_after_20s_user_login_required_no_credentials_entered")
            }
            SystemClock.sleep(200)
        }
        result.put("requires_user_login", false)
        val navigate = MainActivity::class.java.getDeclaredMethod("navigate", String::class.java).apply { isAccessible = true }
        fun open(target: String): String = main {
            val candidates = setOf("setting:$target", "drawer:$target", "home:$target")
            val button = views(activity.window.decorView).firstOrNull {
                it.tag?.toString() in candidates && visible(it) && it.isEnabled && it.isClickable
            }
            if (button != null) {
                check(button.performClick()); "view_performClick:${button.tag}"
            } else { navigate.invoke(activity, target); "reflection_navigate_not_button_verification" }
        }
        fun pending(): JSONArray = main {
            val values = JSONArray()
            for (view in views(activity.window.decorView)) {
                if (recheck && !visible(view)) continue
                if (!view.javaClass.name.startsWith("com.yichen.android.")) continue
                for (member in view.javaClass.declaredFields) {
                    if (member.type != java.lang.Boolean.TYPE || !member.name.contains("pending", true)) continue
                    member.isAccessible = true
                    if (member.getBoolean(view)) values.put("${view.javaClass.simpleName}.${member.name}")
                }
            }
            values
        }
        val routes = if (recheck) listOf("runtime_policy", "tools", "storage")
        else if (more) listOf("settings", "framework", "appearance", "framework", "device", "framework",
            "about", "framework", "diagnostics", "framework", "framework_stickers", "settings", "beichen",
            "runtime_policy", "beichen", "tools", "beichen", "memory", "beichen", "automation",
            "beichen", "experiments", "experimental_core", "beichen", "furnace", "persona",
            "framework", "notebook", "framework", "workbench", "workbench-tab-channels", "workbench-tab-settings")
        else listOf("settings", "framework", "personal", "framework", "storage", "settings",
            "beichen", "furnace", "model", "furnace", "memes", "framework", "workbench")
        result.put("route_set", if (recheck) "visible_pending_recheck" else if (more) "additional_native_readonly" else "original")
        var loadedFailures = 0
        val trace = if (recheck) {
            val script = File(evidence, "ui_storage_failure_trace.py")
            test.context.assets.open(script.name).use { source -> script.outputStream().use { source.copyTo(it) } }
            Python.getInstance().getModule("runpy").callAttr("run_path", script.path).also {
                it.callAttr("__getitem__", "begin").call()
            }
        } else null
        try {
        for (target in routes) {
            val entry = JSONObject().put("requested_route", target)
            pages.put(entry)
            val tab = target.takeIf { it.startsWith("workbench-tab-") }?.removePrefix("workbench-tab-")
            if (tab == null) entry.put("entry", open(target)) else {
                main {
                    val button = checkNotNull(activity.window.decorView.findViewWithTag<View>("workbench:tab:$tab"))
                    check(visible(button) && button.isEnabled && button.performClick())
                }
                entry.put("entry", "view_performClick:workbench:tab:$tab")
            }
            test.waitForIdleSync()
            main {
                val access = field("deviceAccess").get(activity)
                val dialog = access.javaClass.getDeclaredField("guideDialog").apply { isAccessible = true }
                    .get(access) as? AlertDialog
                if (dialog?.isShowing == true) {
                    val close = dialog.getButton(AlertDialog.BUTTON_NEGATIVE)
                    check(close.text.toString() == activity.getString(R.string.ui_device_guide_close))
                    check(close.performClick())
                    entry.put("startup_guide_closed_without_authorization", true)
                }
            }
            val until = SystemClock.elapsedRealtime() + if (recheck) 20000 else 4000
            var active = pending()
            while (active.length() > 0 && SystemClock.elapsedRealtime() < until) {
                SystemClock.sleep(100); active = pending()
            }
            entry.put("remaining_pending_fields", active).put("pending_wait_timed_out", active.length() > 0)
            if (recheck) {
                entry.put("loaded_check_passed", active.length() == 0)
                if (active.length() > 0) loadedFailures++
                if (target == "storage") main {
                    val storage = views(activity.window.decorView).filterIsInstance<StorageDetailsPage>().single { visible(it) }
                    fun value(name: String) = StorageDetailsPage::class.java.getDeclaredField(name)
                        .apply { isAccessible = true }.get(storage)
                    val rawCode = value("cacheError") as? String
                    val safeCode = rawCode?.takeIf { it.length <= 160 && it.matches(Regex("[A-Za-z0-9_.:-]+")) }
                    entry.put("storage_cache_error_present", rawCode != null)
                        .put("storage_cache_error_code", safeCode ?: if (rawCode == null) JSONObject.NULL else "redacted_non_code_error")
                        .put("storage_cache_nonnull", value("cache") != null)
                        .put("storage_formal_nonnull", value("formal") != null)
                    val ready = rawCode == null && value("cache") != null && value("formal") != null
                    entry.put("storage_real_owner_snapshot_ready", ready)
                    if (!ready) loadedFailures++
                }
            }
            main {
                entry.put("actual_route", route())
                val expected = if (tab == null) target else "workbench"
                check(route() == expected) { "navigation_route_mismatch:$target:${route()}" }
                if (tab != null) {
                    val button = activity.window.decorView.findViewWithTag<android.widget.RadioButton>("workbench:tab:$tab")
                    check(button.isChecked) { "workbench_tab_click_not_selected:$tab" }
                    entry.put("selected_tab", tab)
                }
            }
            MaintenanceNativeFrames.await(test, main { activity.window.decorView }, "page-$target")
            main {
                val controls = JSONArray()
                views(activity.window.decorView).filter { visible(it) && it.tag != null }.forEach {
                    controls.put(JSONObject().put("tag", it.tag.toString()).put("enabled", it.isEnabled)
                        .put("clickable", it.isClickable).put("class", it.javaClass.simpleName))
                }
                entry.put("visible_tagged_controls", controls)
            }
            val name = "page-${pages.length()}-$target.png"
            val bitmap = checkNotNull(test.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, name).outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { bitmap.recycle() }
            entry.put("screenshot", name)
        }
        } finally {
            trace?.let { result.put("storage_safe_trace", JSONObject(it.callAttr("__getitem__", "finish").call().toString())) }
        }
        result.put("uncovered", JSONArray().put("search_configuration_dialog_open_cancel_not_verified")
            .put("dynamic_webviews_remote_server_network_and_permission_actions_excluded")
            .put("offscreen_controls_and_editing_actions"))
        result.put("passed", loadedFailures == 0)
        check(loadedFailures == 0) { "visible_page_load_or_storage_snapshot_failure_count:$loadedFailures" }
    }
}
