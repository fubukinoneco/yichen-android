package com.yichen.android

import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual Android View; scripted read-only transport, not a business/model test. */
internal object MemoryBrowserViewProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>()
            val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        var scope = "memory-view-fixture-a"
        var defer = false
        val held = mutableListOf<Pair<(JSONObject?, String?) -> Unit, JSONObject>>()
        val requests = mutableListOf<Pair<String, JSONObject>>()
        val modified = "2026-10-04T00:00:00.000Z"
        val small = JSONObject().put("path", JSONArray(listOf("易辰框架", "对话", "7")))
            .put("canonical_memory_id", "view-fixture:m0").put("zone_schema_version", 1)
            .put("memory_type", "inbound.human_message").put("source_identity", JSONObject().put("kind", "human"))
            .put("body_parts", JSONArray().put(JSONObject().put("kind", "text").put("text", "安卓记忆浏览界面测试")))
            .put("relations", JSONArray()).put("memory_status", JSONObject().put("state", "normal"))
            .put("final_standard_information", JSONObject().put("test_fixture", true).put("original_text", "原始信息只读标记"))
        val large = JSONObject().put("fixture", "分块来源" + "界".repeat(18000)).toString().toByteArray(Charsets.UTF_8)
        var firstChunkEnd = 0
        lateinit var page: MemoryBrowserPage
        lateinit var overlay: ScrollView
        fun find(key: String): View = page.findViewWithTag<View>(key) ?: error("memory_view_missing:$key")
        fun texts(view: View): List<String> = when (view) {
            is ViewGroup -> (0 until view.childCount).flatMap { texts(view.getChildAt(it)) }
            is TextView -> listOf(view.text.toString())
            else -> emptyList()
        }
        fun click(key: String) { check(find(key).isEnabled); check(find(key).performClick()) }
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = MemoryBrowserPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                requests.add(operation to JSONObject(payload.toString()))
                val response = if (operation == "business_query") {
                    val offset = payload.getInt("offset")
                    val rows = JSONArray()
                    for (index in offset until minOf(offset + 10, 12)) {
                        rows.put(JSONObject().put("record_id", "m$index").put("read_dataset", "formal_memory")
                            .put("modified_at", modified).put("content_preview", "$scope 记忆 $index"))
                    }
                    JSONObject().put("records", rows).put("total", 12)
                        .put("dataset", payload.getString("dataset")).put("limit", 10).put("offset", offset)
                        .put("page_size", 10).put("page_count", 2).put("page_complete", true)
                        .put("has_more", offset == 0).put("truncated", false).put("output_bytes", rows.toString().toByteArray(Charsets.UTF_8).size)
                        .put("next_offset", if (offset == 0) 10 else JSONObject.NULL)
                } else {
                    check(operation == "business_get" && payload.getString("modified_at") == modified)
                    val raw = if (payload.getString("record_id") == "m1") large else small.toString().toByteArray(Charsets.UTF_8)
                    val offset = payload.getInt("byte_offset")
                    var end = minOf(offset + payload.getInt("max_output_bytes"), raw.size)
                    while (end < raw.size && raw[end].toInt() and 0xc0 == 0x80) end--
                    if (payload.getString("record_id") == "m1" && offset == 0) firstChunkEnd = end
                    JSONObject().put("chunk_text", String(raw, offset, end - offset, Charsets.UTF_8))
                        .put("dataset", payload.getString("dataset")).put("record_id", payload.getString("record_id"))
                        .put("modified_at", modified).put("byte_offset", offset)
                        .put("chunk_bytes", end - offset).put("total_bytes", raw.size)
                        .put("next_offset", if (end < raw.size) end else JSONObject.NULL)
                }
                if (defer) held.add(reply to response) else reply(response, null)
            }, { scope }, { error ->
                report.put("memory_browser_projection_error_type", error.javaClass.simpleName)
                report.put("memory_browser_projection_failure_frames", JSONArray(error.stackTrace.filter {
                    it.className.startsWith("com.yichen.android.") || it.className.startsWith("android.")
                }.take(6).map { JSONObject().put("file", it.fileName).put("line", it.lineNumber).put("function", it.methodName) }))
            })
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
                check(requests.last().second.getInt("offset") == 0)
                (find("memory-browser:query") as EditText).setText("draft-not-submitted")
                click("memory-browser:next")
                check(requests.last().second.getInt("offset") == 10)
                check(requests.last().second.getString("query_text").isEmpty())
                check(!find("memory-browser:next").isEnabled)
                click("memory-browser:previous")
                click("memory-browser:search")
                check(requests.last().second.getString("query_text") == "draft-not-submitted")
            }
            instrumentation.waitForIdleSync()
            screenshot("memory-browser-fixture-list")
            main {
                report.put("memory_browser_fixture_stage", "select_small")
                click("memory-browser:record:m0")
                report.put("memory_browser_fixture_stage", "small_read_returned")
                check(requests.last().first == "business_get")
                report.put("memory_browser_fixture_stage", "small_body")
                check(texts(page).any { it.contains("安卓记忆浏览界面测试") })
                check(texts(page).any { it.contains("原始信息只读标记") })
                check(page.findViewWithTag<View>("memory-browser:dataset") == null)
                check(!find("memory-browser:next").isEnabled)
            }
            instrumentation.waitForIdleSync()
            screenshot("memory-browser-fixture-detail")
            main {
                check(page.handleBack()); check(!page.handleBack())
                click("memory-browser:record:m1")
                check(find("memory-browser:next").isEnabled)
                click("memory-browser:next")
                check(requests.last().second.getInt("byte_offset") == firstChunkEnd)
                check(!find("memory-browser:next").isEnabled)
            }
            instrumentation.waitForIdleSync()
            screenshot("memory-browser-fixture-chunk")
            main {
                click("memory-browser:previous")
                check(requests.last().second.getInt("byte_offset") == 0)
                click("memory-browser:back-list")
                defer = true; click("memory-browser:next")
                page.setForeground(false)
                val interruptedList = held.removeAt(0)
                defer = false; page.setForeground(true)
                check(requests.last().first == "business_query" && requests.last().second.getInt("offset") == 10)
                interruptedList.second.getJSONArray("records").getJSONObject(0).put("content_preview", "STALE_LIST")
                interruptedList.first(interruptedList.second, null)
                check(texts(page).none { it.contains("STALE_LIST") })
                click("memory-browser:previous")
                click("memory-browser:record:m1")
                defer = true; click("memory-browser:next")
                check(held.size == 1)
                page.setForeground(false)
                val old = held.removeAt(0)
                defer = false; page.setForeground(true)
                check(requests.last().first == "business_get")
                check(requests.last().second.getString("record_id") == "m1" && requests.last().second.getString("modified_at") == modified)
                check(requests.last().second.getInt("byte_offset") == firstChunkEnd && firstChunkEnd > 0)
                old.first(JSONObject().put("chunk_text", "STALE_BACKGROUND"), null)
                check(texts(page).none { it.contains("STALE_BACKGROUND") })
                click("memory-browser:back-list")
                defer = true; click("memory-browser:record:m0")
                val oldDetail = held.removeAt(0)
                defer = false; check(page.handleBack())
                check(requests.last().first == "business_query" && !page.handleBack())
                oldDetail.first(JSONObject().put("chunk_text", "STALE_BACK_DETAIL"), null)
                check(texts(page).none { it.contains("STALE_BACK_DETAIL") })
                defer = true; click("memory-browser:record:m0")
                val failed = held.removeAt(0)
                defer = false; failed.first(null, "xingshi.formal.business.modified_at_conflict")
                val afterFailure = requests.size
                repeat(3) { page.project(scope) }
                check(requests.size == afterFailure)
                click("memory-browser:back-list")
                defer = true; click("memory-browser:next")
                check(held.size == 1)
                val oldScope = held.removeAt(0)
                scope = "memory-view-fixture-b"; defer = false; page.project(scope)
                check(requests.last().second.getInt("offset") == 0)
                oldScope.first(oldScope.second, null)
                check(texts(page).none { it.contains("memory-view-fixture-a") })
                val count = requests.size
                page.setForeground(false)
                scope = "memory-view-fixture-c"; page.project(scope)
                check(requests.size == count)
                page.release()
                check(!find("memory-browser:search").isEnabled)
            }
            report.put("memory_browser_actual_view_scripted_transport", true)
                .put("memory_browser_list_paging_and_committed_search", true)
                .put("memory_browser_detail_and_utf8_chunk_navigation", true)
                .put("memory_browser_background_and_scope_fences", true)
                .put("memory_browser_native_back_to_list_and_late_detail_fence", true)
                .put("memory_browser_failure_does_not_auto_retry", true)
                .put("memory_browser_view_fixture_has_no_business_or_model_writes", true)
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }
}
