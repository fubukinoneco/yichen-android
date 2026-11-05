package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Run only on the approved isolated synthetic installation, never a personal installation. */
class UiReleaseValidationInstrumentation : Instrumentation() {
    private var approved = false
    private var mode = "fixtures"
    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        approved = arguments?.getString("synthetic_install") == "true"
        mode = arguments?.getString("mode") ?: "fixtures"
        start()
    }

    private fun <T> main(action: () -> T): T {
        var value: T? = null
        var failure: Throwable? = null
        runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
        failure?.let { throw it }
        @Suppress("UNCHECKED_CAST") return value as T
    }

    override fun onStart() {
        val report = JSONObject().put("passed", false)
            .put("scope", "original_MainActivity_container_actual_views_synthetic_transport")
            .put("owner_lifecycle_runs", true).put("synthetic_install_required", true)
            .put("fixture_model_calls", 0).put("fixture_identity_or_authorization_mutations", 0)
            .put("profile_and_task_layouts_covered", false)
        var activity: Activity? = null
        var evidence: File? = null
        try {
            check(approved) { "synthetic_install=true required; isolated emulator only" }
            evidence = File(targetContext.getExternalFilesDir(null), "ui-release-${System.currentTimeMillis()}")
                .apply { check(mkdirs()) }
            activity = startActivitySync(Intent(targetContext, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            check(mode in setOf("fixtures", "pages", "pages_more", "pages_recheck", "layout", "composer"))
            report.put("mode", mode)
            if (mode == "composer") {
                report.put("scope", "original_composer_views_isolated_owner_execution_blocked_synthetic_quick_host")
                ComposerPrimaryActionViewProbe.verify(activity, this, report, evidence)
            } else if (mode == "layout") {
                report.put("scope", "actual_views_synthetic_layout_and_task_button_contracts")
                UiReleaseLayoutProbe.verify(activity, this, report, evidence)
            } else if (mode in setOf("pages", "pages_more", "pages_recheck")) {
                report.put("scope", "original_MainActivity_read_only_navigation_on_approved_synthetic_install")
                UiReleasePageScanProbe.verify(activity as MainActivity, this, report, evidence,
                    more = mode == "pages_more", recheck = mode == "pages_recheck")
            } else {
                ChannelsCallbackViewProbe.verify(activity, this, report)
                storage(activity, report, evidence)
            }
            report.put("passed", true)
        } catch (error: Throwable) {
            report.put("failure", error.stackTraceToString())
        } finally {
            activity?.let { host -> main { host.finish() } }
            evidence?.let { File(it, "report.json").writeText(report.toString(2)) }
            finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report", report.toString()); putString("evidence", evidence?.absolutePath) })
        }
    }

    private fun storage(activity: Activity, report: JSONObject, evidence: File) {
        val replies = mutableMapOf<String, (JSONObject?, String?) -> Unit>()
        val identity = JSONObject().put("authenticated", true).put("formal_ready", true)
            .put("auth_session_id", "TEST_ONLY_RELEASE_UI")
        val parent = main { activity.window.decorView as ViewGroup }
        val overlay = main { ScrollView(activity).apply { setBackgroundColor(android.graphics.Color.WHITE) } }
        val page = main {
            StorageDetailsPage(activity, UiDisplayProfile.resolve(100), { identity }, { operation, _, reply ->
                check(operation == "snapshot" || operation == "cache_snapshot") { "fixture_write_forbidden:$operation" }
                check(replies.put(operation, reply) == null)
            }).also { overlay.addView(it); parent.addView(overlay, ViewGroup.LayoutParams(-1, -1)) }
        }
        fun field(name: String) = StorageDetailsPage::class.java.getDeclaredField(name).apply { isAccessible = true }
        fun loading() {
            check(!page.findViewWithTag<View>("storage:refresh").isEnabled)
            check((field("status").get(page) as TextView).text.toString() == activity.getString(R.string.ui_storage_loading))
        }
        try {
            main { page.project(identity); page.setForeground(true) }
            val deadline = SystemClock.elapsedRealtime() + 15000
            while (main { field("physicalPending").getBoolean(page) }) {
                check(SystemClock.elapsedRealtime() < deadline) { "physical_stats_timeout" }
                SystemClock.sleep(50)
            }
            main {
                check(field("physical").get(page) != null)
                loading()
                replies.getValue("cache_snapshot")(JSONObject().put("eligible_bytes", 0L), null)
                loading()
                replies.getValue("snapshot")(JSONObject().put("categories", JSONArray()), null)
                check(page.findViewWithTag<View>("storage:refresh").isEnabled)
            }
            MaintenanceNativeFrames.await(this, page, "release-storage-complete")
            val bitmap = checkNotNull(getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "storage-complete.png").outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { bitmap.recycle() }
            report.put("storage_loading_order", JSONObject().put("physical_then_cache_then_formal", true)
                .put("actual_local_physical_statistics_read", true).put("transport", "synthetic_read_only")
                .put("cleanup_called", false))
        } finally { main { page.release(); parent.removeView(overlay) } }
    }
}
