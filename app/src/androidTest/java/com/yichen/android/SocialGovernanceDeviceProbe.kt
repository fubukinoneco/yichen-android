package com.yichen.android

import android.app.Instrumentation
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.concurrent.atomic.AtomicReference

/** Original registered page/commands only. Password is a caller parameter, never fixture/log output. */
internal object SocialGovernanceDeviceProbe {
    fun run(instrumentation: Instrumentation, activity: MainActivity, password: String, fixtureToken: String,
        screenshot: (String) -> Unit = {}): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper())
        check(password.isNotEmpty() && password.length <= 4096 && Regex("[0-9a-f]{32}").matches(fixtureToken))
        val report = JSONObject().put("test_only", true).put("scope", "registered_social_page_and_original_password_commands")
            .put("password_logged", false).put("paid_calls", 0).put("network_calls_initiated", 0)
        val owner = activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        val identityMethod = owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }
        fun <T> main(task: () -> T): T {
            val result = AtomicReference<T>()
            val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(task()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        fun identity() = main { identityMethod.invoke(owner) as JSONObject }
        fun views(): List<View> {
            val queue = ArrayDeque<View>().apply { add(activity.findViewById(android.R.id.content)) }
            val output = ArrayList<View>()
            while (queue.isNotEmpty()) {
                check(output.size < 2048) { "social_ui_tree_budget" }
                val value = queue.removeFirst(); output.add(value)
                if (value is ViewGroup) for (index in 0 until value.childCount) queue.add(value.getChildAt(index))
            }
            return output
        }
        fun find(key: String): View = views().firstOrNull { it.tag == key && it.isShown }
            ?: error("social_ui_tag_missing")
        fun click(key: String) {
            report.put("last_ui_action", key)
            val view = find(key); check(view.isEnabled && view.performClick())
        }
        fun texts(root: View): List<String> {
            val queue = ArrayDeque<View>().apply { add(root) }
            val output = ArrayList<String>()
            var visited = 0
            while (queue.isNotEmpty()) {
                check(++visited <= 64) { "social_settings_label_budget" }
                val value = queue.removeFirst()
                if (value is TextView) output.add(value.text.toString())
                if (value is ViewGroup) for (index in 0 until value.childCount) queue.add(value.getChildAt(index))
            }
            return output
        }
        fun awaitReady() {
            val deadline = SystemClock.elapsedRealtime() + 30_000
            while (SystemClock.elapsedRealtime() < deadline) {
                val ready = main {
                    val page = views().firstOrNull { it.tag == "social:page" && it.isShown } ?: return@main false
                    val pending = page.javaClass.getDeclaredField("pending").apply { isAccessible = true }.getBoolean(page)
                    !pending && find("social:create").isEnabled && find("social:refresh").isEnabled
                }
                if (ready) return
                SystemClock.sleep(50)
            }
            error("social_real_page_not_ready")
        }
        val initial = identity()
        check(initial.optBoolean("authenticated") && initial.optBoolean("formal_ready"))
        var phase = "real_page_entry"
        var entered = false
        try {
            main { click("nav:home"); click("nav:settings"); click("setting:beichen"); click("setting:memory") }
            phase = "real_settings_labels"
            main {
                val directory = activity.getString(R.string.ui_social_directory_title)
                val settings = activity.getString(R.string.ui_social_title)
                val directoryRow = find("setting:social_directory")
                val settingsRow = find("setting:social_governance")
                check(directory.isNotBlank() && settings.isNotBlank() && directory != settings &&
                    directory in texts(directoryRow) && settings in texts(settingsRow))
                report.put("directory_row_type", directoryRow.javaClass.simpleName)
                    .put("settings_row_type", settingsRow.javaClass.simpleName)
                report.put("directory_and_settings_entries_distinct", true)
                click("setting:social_governance"); entered = true
            }
            phase = "real_page_load"
            awaitReady()
            instrumentation.waitForIdleSync()
            phase = "actual_group_projection"
            main {
                val page = find("social:page")
                val groups = page.javaClass.getDeclaredField("groups").apply { isAccessible = true }.get(page) as JSONArray
                val nativeRows = (0 until groups.length()).associate { index ->
                    val row = groups.getJSONObject(index); row.getString("group_id") to row
                }
                val displayed = views().filter { it.isShown && (it.tag as? String)?.startsWith("social:group:") == true }
                check(displayed.isNotEmpty()) { "social_actual_groups_missing" }
                for (view in displayed) {
                    val row = requireNotNull(nativeRows[(view.tag as String).removePrefix("social:group:")])
                    check(view is ViewGroup)
                    val subject = view.findViewWithTag<ViewGroup>("social:row-open:${row.getString("group_id")}")
                        ?: error("social_actual_group_subject_missing")
                    check((0 until subject.childCount).map { subject.getChildAt(it) }
                        .filterIsInstance<TextView>().any { it.text.toString() == row.getString("display_name") })
                }
                report.put("actual_original_group_rows_projected", displayed.size).put("fake_social_dto_used", false)
            }
            screenshot("social-governance-registered-read-only")
            phase = "clear_return"
            main {
                click("nav:back"); entered = false
                check(find("setting:social_governance").isEnabled && find("setting:social_directory").isEnabled)
                report.put("real_back_returns_to_distinct_entries", true)
            }
            phase = "original_business_commands"
            val source = instrumentation.context.assets.open("social_governance_device_probe.py")
                .bufferedReader(Charsets.UTF_8).use { it.readText() }
            check(source.toByteArray(Charsets.UTF_8).size <= 64 * 1024)
            val python = Python.getInstance()
            val namespace = python.getModule("builtins").callAttr("dict")
            python.getModule("builtins").callAttr("exec", source, namespace)
            val business = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__", password, fixtureToken).toString())
            report.put("business", business).put("passed", business.optBoolean("passed"))
            val after = identity()
            for (key in listOf("auth_session_id", "generation", "formal_person_id", "workspace_database_key"))
                check(after.get(key) == initial.get(key)) { "social_actual_identity_changed" }
            check(after.optBoolean("authenticated"))
            report.put("actual_identity_unchanged", true)
        } catch (error: Exception) {
            report.put("passed", false).put("failed_phase", phase).put("error_type", error.javaClass.simpleName)
            val frames = JSONArray()
            var cause: Throwable? = error
            repeat(3) {
                val failure = cause
                if (failure != null) {
                    failure.stackTrace.filter { it.className.startsWith("com.yichen.android.") }.take(8).forEach { frame ->
                        frames.put(JSONObject().put("type", failure.javaClass.simpleName).put("class", frame.className)
                            .put("method", frame.methodName).put("file", frame.fileName).put("line", frame.lineNumber))
                    }
                }
                cause = failure?.cause
            }
            report.put("safe_failure_frames", frames)
        } finally {
            // Display navigation only; never stop the owner or replay an unknown business action.
            runCatching { main {
                if (entered && views().any { it.tag == "social:page" && it.isShown }) click("nav:back")
                if (views().any { it.tag == "setting:social_governance" && it.isShown }) click("nav:back")
                if (views().any { it.tag == "setting:memory" && it.isShown }) click("nav:back")
                if (views().any { it.tag == "setting:beichen" && it.isShown }) click("nav:back")
            } }.onFailure { report.put("display_cleanup_unknown", true) }
        }
        return report
    }
}
