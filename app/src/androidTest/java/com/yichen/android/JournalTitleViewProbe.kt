package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Production journal Views with synthetic read-only query/get responses. */
internal object JournalTitleViewProbe {
    fun verify(activity: Activity, instrumentation: Instrumentation): JSONObject {
        val result = AtomicReference<JSONObject>()
        val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync {
            try {
                fun visibleTexts(view: View): List<String> = when {
                    view.visibility != View.VISIBLE -> emptyList()
                    view is ViewGroup -> (0 until view.childCount).flatMap { visibleTexts(view.getChildAt(it)) }
                    view is TextView -> listOf(view.text.toString())
                    else -> emptyList()
                }
                var cases = 0
                val parent = activity.window.decorView as ViewGroup
                for (scale in listOf(100, 150)) for (dataset in MemoryBrowserPage.journalDatasets) {
                    val title = "Journal title $dataset"
                    val content = "JOURNAL_BODY_ONCE_$dataset\n" + "Long journal paragraph.\n".repeat(180)
                    val record = JSONObject().put("record_id", "synthetic-journal").put("title", title)
                        .put("content", content).put("period_start", "2026-01-01").put("period_end", "2026-12-31")
                        .put("modified_at", "2026-10-16T00:00:00.000Z")
                    val before = record.toString()
                    var reads = 0
                    val page = MemoryBrowserPage(activity, UiDisplayProfile.resolve(scale), { operation, payload, reply ->
                        check(payload.getString("dataset") == dataset)
                        val response = when (operation) {
                            "business_query" -> JSONObject().put("total", 1).put("next_offset", JSONObject.NULL)
                                .put("records", JSONArray().put(JSONObject(record.toString())))
                            "business_get" -> {
                                reads++
                                check(payload.getString("modified_at") == record.getString("modified_at"))
                                check(payload.getInt("byte_offset") == 0)
                                val raw = record.toString()
                                val bytes = raw.toByteArray(Charsets.UTF_8).size
                                check(bytes <= payload.getInt("max_output_bytes"))
                                JSONObject().put("chunk_text", raw).put("chunk_bytes", bytes)
                                    .put("dataset", dataset).put("record_id", record.getString("record_id"))
                                    .put("modified_at", record.getString("modified_at")).put("byte_offset", 0)
                                    .put("total_bytes", bytes).put("next_offset", JSONObject.NULL)
                            }
                            else -> error("journal_probe_write_forbidden")
                        }
                        reply(response, null)
                    }, { "SYNTHETIC_JOURNAL_SCOPE" }, { throw it }, readOnlyDataset = dataset)
                    parent.addView(page)
                    try {
                        page.project("SYNTHETIC_JOURNAL_SCOPE"); page.setForeground(true)
                        check(visibleTexts(page).count { it == title } == 1)
                        check(visibleTexts(page).none { it.contains("JOURNAL_BODY_ONCE_") })
                        check(page.findViewWithTag<View>("memory-browser:record:synthetic-journal").performClick())
                        val displayed = visibleTexts(page)
                        check(reads == 1)
                        check((page.findViewWithTag<View>("memory-browser:detail-heading") as TextView).text.toString() == title)
                        check(displayed.count { it == title } == 1)
                        check(displayed.count { it.contains("JOURNAL_BODY_ONCE_") } == 1)
                        check(record.toString() == before)
                        cases++
                    } finally {
                        page.release(); parent.removeView(page)
                    }
                }
                result.set(JSONObject().put("cases", cases).put("title_and_body_once", true)
                    .put("synthetic_read_only_transport", true).put("user_records_changed", false))
            } catch (error: Throwable) { failure.set(error) }
        }
        failure.get()?.let { throw it }
        return checkNotNull(result.get())
    }
}
