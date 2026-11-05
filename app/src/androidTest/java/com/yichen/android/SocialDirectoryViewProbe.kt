package com.yichen.android

import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual Android View with synthetic invoke fixtures, not business/model/permission evidence. */
internal object SocialDirectoryViewProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>()
            val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        var scope = "social-view-fixture-a"
        var defer = false
        var maintenanceCalls = 0
        val held = mutableListOf<Pair<(JSONObject?, String?) -> Unit, JSONObject>>()
        val requests = mutableListOf<Pair<String, JSONObject>>()
        val modified = "2026-10-05T00:00:00.000Z"
        val large = JSONObject().put("fixture_only", true).put("text", "界".repeat(18000))
            .toString().toByteArray(Charsets.UTF_8)
        var firstChunkEnd = 0
        lateinit var page: MemoryBrowserPage
        lateinit var overlay: ScrollView
        fun find(key: String): View = page.findViewWithTag<View>(key) ?: error("social_view_missing:$key")
        fun texts(view: View): List<String> = when (view) {
            is ViewGroup -> (0 until view.childCount).flatMap { texts(view.getChildAt(it)) }
            is TextView -> listOf(view.text.toString())
            else -> emptyList()
        }
        fun click(key: String) { check(find(key).isEnabled); check(find(key).performClick()) }
        fun noMaintenance() {
            check(page.findViewWithTag<View>("memory-browser:maintain") == null)
            check(maintenanceCalls == 0)
        }
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = MemoryBrowserPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                requests.add(operation to JSONObject(payload.toString()))
                val dataset = payload.getString("dataset")
                check(dataset in setOf("relationship_records", "social_organizations"))
                val response = when (operation) {
                    "business_query" -> {
                        val offset = payload.getInt("offset")
                        val rows = JSONArray()
                        for (index in offset until minOf(offset + 10, 12)) {
                            rows.put(JSONObject().put("record_id", "fixture:$dataset:$index").put("read_dataset", dataset)
                                .put("modified_at", modified).put("content_preview", "$scope TEST ONLY $dataset $index"))
                        }
                        JSONObject().put("records", rows).put("total", 12)
                            .put("next_offset", if (offset == 0) 10 else JSONObject.NULL)
                    }
                    "business_get" -> {
                        check(payload.getString("modified_at") == modified)
                        val id = payload.getString("record_id")
                        val raw = if (id.endsWith(":1")) large else JSONObject().put("fixture_only", true)
                            .put("text", "TEST ONLY 社会关系详情").toString().toByteArray(Charsets.UTF_8)
                        val offset = payload.getInt("byte_offset")
                        var end = minOf(offset + payload.getInt("max_output_bytes"), raw.size)
                        while (end < raw.size && raw[end].toInt() and 0xc0 == 0x80) end--
                        if (id.endsWith(":1") && offset == 0) firstChunkEnd = end
                        JSONObject().put("dataset", dataset).put("record_id", id).put("modified_at", modified)
                            .put("byte_offset", offset).put("chunk_text", String(raw, offset, end - offset, Charsets.UTF_8))
                            .put("chunk_bytes", end - offset).put("total_bytes", raw.size)
                            .put("next_offset", if (end < raw.size) end else JSONObject.NULL)
                    }
                    else -> error("social_fixture_unexpected_operation:$operation")
                }
                if (defer) held.add(reply to response) else reply(response, null)
            }, { scope }, { error -> throw error }, onMaintain = { maintenanceCalls++ }, socialOnly = true)
            overlay = ScrollView(activity).apply {
                setBackgroundColor(android.graphics.Color.WHITE)
                setPadding(24, 72, 24, 40)
                addView(page, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope); page.setForeground(true)
        }
        try {
            main {
                val selector = find("memory-browser:dataset") as Spinner
                check(selector.count == 2)
                check(selector.getItemAtPosition(0) == activity.getString(R.string.ui_memory_relationships))
                check(selector.getItemAtPosition(1) == activity.getString(R.string.ui_memory_organizations))
                check(requests.size == 1 && requests.single().first == "business_query")
                check(requests.single().second.getString("dataset") == "relationship_records")
                noMaintenance()
                click("memory-browser:record:fixture:relationship_records:0")
                check(requests.size == 2 && requests.last().first == "business_get")
                check(texts(page).any { it.contains("TEST ONLY 社会关系详情") })
                noMaintenance()
            }
            instrumentation.waitForIdleSync()
            screenshot("social-directory-fixture-detail")
            main {
                click("memory-browser:back-list"); click("memory-browser:next")
                check(requests.last().second.getInt("offset") == 10)
                check(!find("memory-browser:next").isEnabled)
                click("memory-browser:previous"); click("memory-browser:record:fixture:relationship_records:1")
                click("memory-browser:next")
                check(firstChunkEnd > 0 && requests.last().second.getInt("byte_offset") == firstChunkEnd)
                check(!find("memory-browser:next").isEnabled)
                click("memory-browser:previous")
                check(requests.last().second.getInt("byte_offset") == 0)
                click("memory-browser:back-list")
                (find("memory-browser:dataset") as Spinner).setSelection(1)
            }
            instrumentation.waitForIdleSync()
            main {
                check(requests.last().second.getString("dataset") == "social_organizations")
                click("memory-browser:record:fixture:social_organizations:0")
                check(requests.last().first == "business_get")
                check(requests.last().second.getString("dataset") == "social_organizations")
                noMaintenance()
                click("memory-browser:back-list")
            }
            instrumentation.waitForIdleSync()
            screenshot("social-directory-fixture-list")
            main {
                defer = true; click("memory-browser:next")
                val interrupted = held.removeAt(0)
                page.setForeground(false)
                interrupted.second.getJSONArray("records").getJSONObject(0).put("content_preview", "STALE_SOCIAL_BACKGROUND")
                interrupted.first(interrupted.second, null)
                check(texts(page).none { it.contains("STALE_SOCIAL_BACKGROUND") })
                val pausedCount = requests.size
                page.project(scope)
                check(requests.size == pausedCount)
                defer = false; page.setForeground(true)
                check(requests.size == pausedCount + 1 && requests.last().second.getInt("offset") == 10)
                click("memory-browser:previous")
                defer = true; click("memory-browser:record:fixture:social_organizations:0")
                val oldScope = held.removeAt(0)
                scope = "social-view-fixture-b"; defer = false; page.project(scope)
                oldScope.first(oldScope.second, null)
                check(texts(page).none { it.contains("TEST ONLY 社会关系详情") || it.contains("social-view-fixture-a") })
                defer = true; click("memory-browser:next")
                val currentScopeFence = held.removeAt(0)
                scope = "social-view-fixture-c"
                currentScopeFence.second.getJSONArray("records").getJSONObject(0).put("content_preview", "STALE_SOCIAL_CURRENT_SCOPE")
                currentScopeFence.first(currentScopeFence.second, null)
                check(texts(page).none { it.contains("STALE_SOCIAL_CURRENT_SCOPE") })
                defer = false; page.project(scope)
                defer = true; click("memory-browser:record:fixture:social_organizations:0")
                val afterRelease = held.removeAt(0)
                page.release()
                val releasedCount = requests.size
                afterRelease.first(afterRelease.second, null)
                page.setForeground(true); page.project(null)
                find("memory-browser:search").performClick()
                check(requests.size == releasedCount)
                check(!find("memory-browser:search").isEnabled)
                check(texts(page).none { it.contains("TEST ONLY 社会关系详情") })
                noMaintenance()
            }
            report.put("social_directory_actual_view_synthetic_invoke_fixture", true)
                .put("social_directory_two_existing_datasets_and_query_get", true)
                .put("social_directory_list_paging_and_utf8_detail", true)
                .put("social_directory_background_scope_release_fences", true)
                .put("social_directory_no_maintenance_even_with_callback", true)
                .put("social_directory_real_business_verified", false)
                .put("social_directory_real_model_or_volcano_verified", false)
                .put("social_directory_real_identity_or_permission_decision_verified", false)
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }
}
