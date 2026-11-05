package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.content.Context
import android.content.ContextWrapper
import android.graphics.Bitmap
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicReference

/** Real Android views and FD operations, explicitly synthetic identity/transport. */
internal object ManualCacheDeviceProbe {
    private fun <T> main(test: Instrumentation, action: () -> T): T {
        val value = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
        test.runOnMainSync { try { value.set(action()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }; return value.get()
    }
    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
    private fun await(test: Instrumentation, check: () -> Boolean) {
        val end = SystemClock.elapsedRealtime() + 15000
        while (!main(test, check)) { check(SystemClock.elapsedRealtime() < end) { "fixture_cache_wait_timeout" }; SystemClock.sleep(40) }
    }
    fun verify(activity: MaintenanceFixtureActivity, test: Instrumentation, report: JSONObject, evidence: File) {
        val result = JSONObject().put("passed", false).put("paid_calls", 0).put("registered_identity", false)
            .put("coverage", "actual_android_views_synthetic_transport_and_isolated_native_cache_fd")
            .put("real_owner_authorization_verified", false).put("user_cache_deleted", false)
        report.put("manual_cache_device", result)
        if (!Python.isStarted()) Python.start(AndroidPlatform(test.targetContext))
        val script = File(evidence, "mechanism_device_files_probe.py")
        test.context.assets.open(script.name).use { source -> script.outputStream().use { source.copyTo(it) } }
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", script.path)
        val fileProbe = namespace.callAttr("get", "cache_json")
        val root = File(evidence, "cache-app").apply { check(!exists() && mkdir()) }
        File(root, "code_cache").apply { check(mkdir()) }
        val isolated = object : ContextWrapper(activity) {
            override fun getApplicationContext(): Context = this
            override fun getDataDir(): File = root
            override fun getCodeCacheDir(): File = File(root, "code_cache")
        }
        val port = MobileUserAttachmentPort(isolated, foreground = { true })
        val auth = "TEST_ONLY_CACHE_AUTH"
        main(test) { port.bind(root, MobileUserAttachmentPort.Scope(auth, "test-only", 1)) }
        val lease = JSONObject(port.beginStorageCleanupJson(auth, 1)).getString("token")
        fun files(operation: String) = JSONObject(fileProbe.callAttr("__call__", port, lease, auth, 1, root.path, operation).toString())
        fileProbe.callAttr("__call__", port, lease, auth, 1, root.path, "prepare")
        var cache = files("cache_snapshot")
        check(cache.getLong("eligible_bytes") == 2100L)
        check(!JSONObject(port.storageCacheRootsJson("invalid", auth, 1)).getBoolean("ok"))
        val operations = mutableListOf<String>()
        val listedCategories = mutableListOf<String>()
        var held: ((JSONObject?, String?) -> Unit)? = null
        val initialReplies = mutableMapOf<String, (JSONObject?, String?) -> Unit>()
        var holdInitialReads = true
        val item = JSONObject().put("id", "test-file-1").put("category", "uploads")
            .put("name", "test-only.txt").put("size_bytes", 8).put("modified_at_unix_ms", 1L)
        val page = main(test) {
            val identity = JSONObject().put("authenticated", true).put("formal_ready", true)
                .put("auth_session_id", auth).put("generation", 1)
            StorageDetailsPage(activity, UiDisplayProfile.resolve(100), { identity }, { operation, payload, reply ->
                operations.add(operation)
                when (operation) {
                    "snapshot" -> if (holdInitialReads) initialReplies[operation] = reply else reply(JSONObject().put("categories", JSONArray()), null)
                    "cache_snapshot" -> { check(payload.length() == 0)
                        if (holdInitialReads) initialReplies[operation] = reply else reply(JSONObject(cache.toString()), null) }
                    "cache_clear" -> { check(payload.length() == 0 && held == null); held = reply }
                    "cleanup_list" -> { listedCategories.add(payload.getString("category"))
                        reply(JSONObject().put("items", JSONArray().put(item)).put("next_offset", JSONObject.NULL)
                            .put("max_selection", 32).put("partial", false), null) }
                    "cleanup_preview" -> { check(payload.getJSONArray("selection").getString(0) == "test-file-1")
                        reply(JSONObject().put("token", "test-only-confirm").put("items", JSONArray().put(item)).put("size_bytes", 8), null) }
                    else -> error("fixture_cache_unexpected_write:$operation")
                }
            }).also { activity.showFixture(it); it.project(identity); it.setForeground(true) }
        }
        fun button(tag: String): View = page.findViewWithTag<View>(tag) ?: error("fixture_cache_button_missing:$tag")
        fun dialog(): AlertDialog {
            val cleanup = StorageDetailsPage::class.java.getDeclaredField("cleanup").apply { isAccessible = true }.get(page)
            return StorageFileCleanupDialog::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(cleanup) as AlertDialog
        }
        try {
            await(test) {
                StorageDetailsPage::class.java.getDeclaredField("physical").apply { isAccessible = true }.get(page) != null
            }
            main(test) {
                fun loading() {
                    check(!button("storage:refresh").isEnabled)
                    val status = StorageDetailsPage::class.java.getDeclaredField("status").apply { isAccessible = true }
                        .get(page) as android.widget.TextView
                    check(status.text.toString() == activity.getString(R.string.ui_storage_loading)) {
                        "fixture_storage_partial_read_announced_complete"
                    }
                }
                loading()
                initialReplies.remove("cache_snapshot")!!.invoke(JSONObject(cache.toString()), null)
                loading()
                holdInitialReads = false
                initialReplies.remove("snapshot")!!.invoke(JSONObject().put("categories", JSONArray()), null)
                check(button("storage:refresh").isEnabled)
                result.put("physical_then_cache_then_formal_completion", true)
            }
            await(test) { page.findViewWithTag<View>("storage:cache-clear")?.isEnabled == true }
            MaintenanceNativeFrames.await(test, page, "manual-cache")
            main(test) { check(button("storage:cache-details").performClick()) }
            MaintenanceNativeFrames.await(test, page, "manual-cache-expanded")
            main(test) { SettingsAdaptationDeviceProbe.verifyTextViewport(page, allowBoundedPreviews = true) }
            val bitmap = checkNotNull(test.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "manual-cache-expanded.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) } }
            finally { bitmap.recycle() }
            for (category in listOf("uploads", "speech")) {
                main(test) { check(button("storage:cleanup:$category").performClick()) }
                test.waitForIdleSync()
                main(test) {
                    val chooser = dialog()
                    val checks = descendants(chooser.window!!.decorView).filterIsInstance<CheckBox>().filter { it.tag != "storage:select-all-page" }
                    check(checks.size == 1 && checks.none { it.isChecked })
                    check(!chooser.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled)
                    checks.single().performClick()
                    check(checks.single().isChecked) { "fixture_cache_checkbox_not_selected" }
                    check(chooser.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                    val confirm = dialog()
                    check(confirm.getButton(AlertDialog.BUTTON_POSITIVE).text == activity.getString(R.string.ui_storage_cleanup_delete))
                    check(confirm.getButton(AlertDialog.BUTTON_NEGATIVE).performClick())
                }
            }
            check("cleanup_confirm" !in operations)
            check(listedCategories == listOf("uploads", "speech"))
            main(test) { check(button("storage:cache-clear").performClick()); page.setForeground(false); page.setForeground(true) }
            val cleared = files("cache_clear")
            cache = files("cache_snapshot")
            main(test) { checkNotNull(held).invoke(cleared, null); held = null }
            await(test) { button("storage:refresh").isEnabled }
            main(test) { check(!button("storage:cache-clear").isEnabled) }
            result.put("actual_bionic_cache_delete", true).put("native_roots_lease_verified", true)
                .put("unlisted_file_retained", true).put("two_categories_checkbox_preview_cancel", true)
                .put("hidden_clear_callback_recovered", true).put("manual_confirm_calls", 0).put("passed", true)
        } finally {
            main(test) { page.release(); port.bind(null, null) }
            check(port.endStorageCleanup(lease))
        }
    }
    fun verifyZip(test: Instrumentation, report: JSONObject, evidence: File) {
        if (!Python.isStarted()) Python.start(AndroidPlatform(test.targetContext))
        val script = File(evidence, "mechanism_device_files_probe.py")
        test.context.assets.open(script.name).use { source -> script.outputStream().use { source.copyTo(it) } }
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", script.path)
        val zip = JSONObject(namespace.callAttr("get", "zip_json").callAttr("__call__",
            File(evidence, "zip-files").canonicalPath).toString())
        report.put("zip_paging_device", zip); check(zip.getBoolean("passed"))
    }
}
