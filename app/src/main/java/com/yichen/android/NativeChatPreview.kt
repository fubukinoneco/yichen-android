package com.yichen.android

import org.json.JSONObject

/** Ephemeral cumulative frame. Never a message, receipt, action grant or history entry. */
internal data class NativeChatPreview(val runId: String, val invocation: String, val sequence: Int, val text: String) {
    companion object {
        private val invocationId = Regex("inv_[0-9a-f]{32}")
        fun from(run: JSONObject?, activeRun: String?, session: String, previous: NativeChatPreview?,
            sanitize: (String) -> String): NativeChatPreview? {
            if (run == null || activeRun.isNullOrBlank() || run.optString("run_id") != activeRun ||
                run.optString("session_id") != session || run.optString("status") != "running" ||
                run.optBoolean("external_workspace") || run.optBoolean("internal_automation")) return null
            val frame = run.optJSONObject("native_preview") ?: return null
            val invocation = frame.opt("invocation_id") as? String ?: return null
            val sequence = frame.opt("sequence") as? Int ?: return null
            val value = frame.opt("text") as? String ?: return null
            if (sequence !in 1..4096 || !invocationId.matches(invocation) ||
                value.length !in 1..65536 || value.isBlank()) return null
            if (previous?.runId == activeRun && previous.invocation == invocation && sequence <= previous.sequence)
                return previous
            return NativeChatPreview(activeRun, invocation, sequence, sanitize(value))
        }
    }
}
