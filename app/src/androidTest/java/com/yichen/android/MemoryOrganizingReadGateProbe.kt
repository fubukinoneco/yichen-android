package com.yichen.android

import android.app.Instrumentation
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Actual SDK Views with labelled callback fixtures, never a business/model read. */
internal object MemoryOrganizingReadGateProbe {
    private data class Request(val operation: String, val payload: JSONObject,
        val reply: (JSONObject?, String?) -> Unit)

    fun verify(context: Context, instrumentation: Instrumentation): JSONObject {
        var checks = 0
        fun requireCheck(value: Boolean, name: String) {
            check(value) { "memory_read_gate.$name" }
            checks++
        }
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun result(marker: String? = null) = JSONObject().put("total", if (marker == null) 0 else 1)
            .put("next_offset", JSONObject.NULL).put("records", JSONArray().apply {
                if (marker != null) put(JSONObject().put("record_id", marker).put("content_preview", marker))
            })
        val scenarios = listOf(null to false) + MemoryBrowserPage.subjectiveDatasets.sorted().map { it to false } +
            listOf(null to true)
        val runChecks = {
            for ((dataset, social) in scenarios) {
                var scope: String? = "labelled-view-scope-a"
                val requests = mutableListOf<Request>()
                val failures = mutableListOf<Exception>()
                val page = MemoryBrowserPage(context, UiDisplayProfile.resolve(100),
                    invoke = { operation, payload, reply -> requests.add(Request(operation, JSONObject(payload.toString()), reply)) },
                    currentScope = { scope }, onProjectionFailure = { failures.add(it) },
                    socialOnly = social, readOnlyDataset = dataset)
                fun has(marker: String) = descendants(page).any {
                    (it is TextView && it.text.toString().contains(marker)) || it.tag == "memory-browser:record:$marker"
                }
                fun search() = page.findViewWithTag<View>("memory-browser:search")
                fun validQuery(request: Request) = request.operation == "business_query" &&
                    request.payload.getInt("limit") == 10 && request.payload.getInt("offset") == 0 &&
                    request.payload.getInt("max_output_bytes") == 40960 &&
                    (dataset == null || request.payload.getString("dataset") == dataset)
                try {
                    page.setReadBlocked(true); page.project(scope); page.setForeground(true)
                    page.project(scope); page.setForeground(true); search().performClick()
                    requireCheck(requests.isEmpty() && !search().isEnabled, "blocked_initial_request")
                    page.setReadBlocked(false)
                    requireCheck(requests.size == 1 && validQuery(requests[0]), "unblock_single_ten_row_query")
                    page.project(scope); page.setReadBlocked(false); page.setForeground(true)
                    requireCheck(requests.size == 1, "unblock_idempotent_while_pending")
                    page.setReadBlocked(true)
                    requests[0].reply(result("labelled-old-blocked-body"), null)
                    requireCheck(!has("labelled-old-blocked-body") && !search().isEnabled, "blocked_late_reply_hidden")
                    page.project(scope); search().performClick(); page.setForeground(false); page.setForeground(true)
                    requireCheck(requests.size == 1, "blocked_lifecycle_no_query")
                    page.setReadBlocked(false)
                    requireCheck(requests.size == 2 && validQuery(requests[1]), "pending_unblock_new_query")
                    requests[0].reply(null, "labelled.old_failure")
                    requireCheck(!has("labelled.old_failure"), "old_error_after_unblock_hidden")
                    requests[1].reply(result("labelled-current-body"), null)
                    requireCheck(has("labelled-current-body") && search().isEnabled, "current_reply_projected")
                    search().performClick()
                    requireCheck(requests.size == 3, "new_read_before_identity_change")
                    scope = "labelled-view-scope-b"; page.project(scope)
                    requireCheck(requests.size == 4 && validQuery(requests[3]) && !has("labelled-current-body"),
                        "identity_change_clears_and_reads")
                    requests[2].reply(result("labelled-wrong-identity-body"), null)
                    requireCheck(!has("labelled-wrong-identity-body"), "wrong_identity_reply_hidden")
                    requests[3].reply(result(), null)
                    requireCheck(search().isEnabled && failures.isEmpty(), "new_identity_empty_success")
                    page.setReadBlocked(true); page.setForeground(false); page.setReadBlocked(false)
                    requireCheck(requests.size == 4, "background_unblock_no_query")
                    page.setForeground(true)
                    requireCheck(requests.size == 5 && validQuery(requests[4]), "foreground_single_resume_query")
                    page.release(); requests[4].reply(result("labelled-released-body"), null)
                    requireCheck(!has("labelled-released-body") && !search().isEnabled, "released_reply_hidden")
                } finally {
                    page.release()
                }
            }
        }
        var mainFailure: Throwable? = null
        instrumentation.runOnMainSync { mainFailure = runCatching(runChecks).exceptionOrNull() }
        mainFailure?.let { throw it }
        return JSONObject().put("checks", checks).put("view_scenario_count", scenarios.size)
            .put("original_sdk_views", true).put("scripted_callback_fixtures_only", true)
            .put("business_reads", 0).put("model_calls", 0).put("main_wiring_device_verified", false)
            .put("user_content_saved", false).put("screenshots_saved", false)
    }
}
