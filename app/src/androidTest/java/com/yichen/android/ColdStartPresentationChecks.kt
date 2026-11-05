package com.yichen.android

import org.json.JSONObject

/** Real presentation hold; synthetic native DTOs, not an authority or cleanup test. */
internal object ColdStartPresentationChecks {
    fun run(): JSONObject {
        var checks = 0
        fun verify(value: Boolean) { check(value); checks += 1 }
        fun record(state: String, marker: Any? = null) = JSONObject().put("run_id", "TEST-old-run")
            .put("job_state", state).put("dispatch_state", "uncertain").put("recovery_required", false).apply {
                if (marker != null) put("cold_start_abandoned", marker)
            }
        val hold = FormalRuntimeHold()
        val payload = JSONObject()
        hold.observe("status", payload, record("cancelled"), false)
        verify(hold.pending)
        hold.observe("status", payload, record("cancelled", "true"), false)
        verify(hold.pending)
        hold.observe("status", payload, record("cancelled", false), false)
        verify(hold.pending)
        hold.observe("status", payload, record("running", true), false)
        verify(hold.pending)
        hold.observe("status", payload, record("cancelled", true), false)
        verify(!hold.pending)
        hold.observe("status", payload, record("failed"), false)
        verify(hold.pending)
        hold.observe("status", payload, record("failed", true), false)
        verify(!hold.pending)
        hold.observe("status", payload, record("succeeded", true), false)
        verify(hold.pending)
        hold.reset()
        hold.observe("enqueue", JSONObject().put("invocation_id", "TEST-invocation"), null, true)
        verify(hold.pending)
        hold.observe("snapshot", payload, JSONObject().put("manual", JSONObject().put("run", record("cancelled", true))), false)
        verify(hold.pending)
        hold.observe("enqueue", JSONObject().put("invocation_id", "TEST-invocation"), record("cancelled", true), false)
        verify(!hold.pending)
        return JSONObject().put("passed", true).put("checks", checks)
            .put("coverage", "TEST_ONLY_native_DTO_presentation_hold")
            .put("native_authority_validated", false).put("business_cleanup_validated", false)
    }
}
