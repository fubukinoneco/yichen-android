package com.yichen.android

import org.json.JSONObject

// Resource holds only; the original host remains the authority for job facts.
internal class FormalRuntimeHold {
    private val runs = linkedSetOf<String>()
    private val unknownAdmissions = linkedSetOf<String>()
    val pending get() = runs.isNotEmpty() || unknownAdmissions.isNotEmpty()

    fun reset() { runs.clear(); unknownAdmissions.clear() }

    fun observe(operation: String, payload: JSONObject, value: JSONObject?, failed: Boolean, failureCode: String? = null) {
        val invocation = payload.optString("invocation_id")
        val admission = operation in setOf("enqueue", "enqueue.current")
        if (failed) {
            if (admission && invocation.isNotEmpty()) {
                if (failureCode in setOf("xingshi.formal.manual_interval_too_short", "xingshi.formal.manual_period_completed"))
                    unknownAdmissions.remove(invocation)
                else unknownAdmissions.add(invocation)
            }
            return
        }
        val run = if (operation == "snapshot") value?.optJSONObject("manual")?.optJSONObject("run") else value
        if (run == null || !run.has("run_id") || !run.has("job_state")) return
        val id = run.optString("run_id")
        if (id.isEmpty()) return
        if (admission && invocation.isNotEmpty()) unknownAdmissions.remove(invocation)
        val terminal = run.optString("job_state") in setOf("succeeded", "failed", "cancelled")
        val abandoned = run.opt("cold_start_abandoned") == true && run.optString("job_state") in setOf("failed", "cancelled")
        val uncertain = !abandoned && (run.optBoolean("recovery_required") ||
            run.optString("dispatch_state") in setOf("dispatching", "uncertain"))
        if (terminal && !uncertain) runs.remove(id) else runs.add(id)
    }
}
