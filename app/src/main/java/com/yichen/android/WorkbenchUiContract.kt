package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject

internal enum class WorkbenchSection {
    TASKS, CHANNELS, SETTINGS;

    companion object {
        fun restored(value: String): WorkbenchSection = when (value) {
            "EXECUTION", "DIAGNOSTICS", "RETENTION" -> SETTINGS
            else -> valueOf(value)
        }
    }
}

internal enum class WorkbenchTaskFilter(val states: List<String>) {
    ALL(emptyList()),
    LIVE(listOf("queued", "active", "waiting_for_beichen", "cancelling", "finalizing")),
    TERMINAL(listOf("terminal")),
}

internal data class WorkbenchExecutionDraft(
    val revision: Long,
    val compression: String,
    val reasoning: String,
    val locale: String,
)

/** In-memory response fencing only; this is not an authentication authority. */
internal class WorkbenchReadFence {
    data class Ticket(val epoch: Long, val sequence: Long, val scope: String)
    private var epoch = 0L
    private var sequence = 0L
    private var scope: String? = null

    fun bind(next: String?): Boolean {
        if (next == scope) return false
        scope = next
        epoch++
        return true
    }

    fun invalidate() { epoch++ }
    fun begin(): Ticket = Ticket(epoch, ++sequence, checkNotNull(scope))
    fun accepts(ticket: Ticket): Boolean = ticket.epoch == epoch && ticket.sequence == sequence && ticket.scope == scope
}

internal object WorkbenchUiContract {
    const val PAGE_SIZE = 50
    private val taskRef = Regex("^task:[0-9a-f]{64}$")
    private val reference = Regex("^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,191}$")
    private val states = setOf("queued", "active", "waiting_for_beichen", "cancelling", "finalizing", "terminal")

    fun request(operation: String): JSONObject = JSONObject().put("schema_version", "2.0").put("operation", operation)

    fun list(filter: WorkbenchTaskFilter, cursor: String?): JSONObject =
        request("llm.control.observation.task.list").put("limit", PAGE_SIZE).apply {
            if (filter.states.isNotEmpty()) put("lifecycle_states", JSONArray(filter.states))
            if (cursor != null) put("cursor", cursor)
        }

    fun get(ref: String): JSONObject = request("llm.control.observation.task.get").put("execution_ref", checkedRef(ref))

    fun transcript(ref: String, cursor: String?): JSONObject = request("llm.control.observation.task.transcript")
        .put("execution_ref", checkedRef(ref)).put("limit", PAGE_SIZE).apply { if (cursor != null) put("cursor", cursor) }

    fun health(): JSONObject = request("llm.control.diagnostics").put("view", "health")
    fun snapshot(): JSONObject = request("llm.control.snapshot")

    fun cancel(ref: String, reason: String, key: String): JSONObject {
        require(reason.isNotBlank() && reason.length <= 2048 && reason == reason.trim() &&
            reason.none { it.code < 32 || it.code in 127..159 }) { "workbench.ui.invalid_cancel_reason" }
        require(key.isNotBlank() && key.length <= 200)
        return request("llm.control.task.cancel").put("execution_ref", checkedRef(ref))
            .put("caller_idempotency_key", key).put("reason", reason)
    }

    fun draft(value: JSONObject): WorkbenchExecutionDraft {
        result(value, "llm.control.snapshot")
        val settings = value.getJSONObject("settings")
        val revision = settings.getLong("settings_revision")
        val compression = settings.getInt("compression_target_tokens")
        val locale = settings.getString("agent_name_display_locale")
        require(revision >= 1 && compression in 1..256000 && locale in setOf("zh-CN", "en"))
        val reasoning = value.optJSONObject("model_settings")?.getString("default_reasoning_option_ref").orEmpty()
        return WorkbenchExecutionDraft(revision, compression.toString(), reasoning, locale)
    }

    fun apply(draft: WorkbenchExecutionDraft, baseline: WorkbenchExecutionDraft, key: String): JSONObject {
        require(draft.revision == baseline.revision && draft.revision >= 1)
        val compression = draft.compression.toIntOrNull()
        require(compression != null && compression in 1..256000) { "workbench.ui.invalid_compression" }
        require(reference.matches(draft.reasoning)) { "workbench.ui.invalid_reasoning" }
        require(draft.locale in setOf("zh-CN", "en"))
        val patch = JSONObject()
        if (compression.toString() != baseline.compression) patch.put("compression_target_tokens", compression)
        if (draft.reasoning != baseline.reasoning) patch.put("default_reasoning_option_ref", draft.reasoning)
        if (draft.locale != baseline.locale) patch.put("agent_name_display_locale", draft.locale)
        require(patch.length() > 0) { "workbench.ui.no_changes" }
        return request("llm.control.apply").put("expected_settings_revision", draft.revision)
            .put("caller_idempotency_key", key).put("patch", patch)
    }

    fun result(value: JSONObject, operation: String) {
        require(value.getString("schema_version") == "2.0" && value.getString("operation") == "$operation.result") {
            "workbench.ui.invalid_response"
        }
    }

    fun task(value: JSONObject): JSONObject {
        checkedRef(value.getString("execution_ref"))
        val state = value.getString("lifecycle_state")
        require(state in states)
        if (state == "terminal") require(value.getString("terminal_disposition") in setOf("completed", "failed", "blocked", "cancelled"))
        value.getJSONObject("display").getString("display_title")
        value.getString("origin_kind")
        return value
    }

    fun tasks(value: JSONObject): List<JSONObject> {
        result(value, "llm.control.observation.task.list")
        val rows = value.getJSONArray("tasks")
        require(rows.length() <= PAGE_SIZE)
        val parsed = (0 until rows.length()).map { task(rows.getJSONObject(it)) }
        require(parsed.map { it.getString("execution_ref") }.distinct().size == parsed.size)
        return parsed
    }

    fun optionalString(value: JSONObject?, key: String): String? = value?.opt(key)?.let { if (it is String && it.isNotBlank()) it else null }

    fun errorCode(value: JSONObject): String? = when (val error = value.opt("error")) {
        is JSONObject -> optionalString(error, "code") ?: "workbench.operation_failed"
        is String -> error.takeIf { it.isNotBlank() }
        else -> null
    }

    fun canCancel(task: JSONObject?): Boolean = task != null && task.getString("lifecycle_state") in
        setOf("queued", "active", "waiting_for_beichen", "finalizing")

    private fun checkedRef(value: String): String = value.also { require(taskRef.matches(it)) { "workbench.ui.invalid_task_ref" } }
}
