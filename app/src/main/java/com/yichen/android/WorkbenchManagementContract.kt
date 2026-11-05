package com.yichen.android

import org.json.JSONObject

internal enum class WorkbenchDiagnosticSection { HEALTH, ERRORS, CATALOG }

internal object WorkbenchManagementContract {
    val androidOperations = setOf(
        "llm.control.catalog", "llm.control.snapshot", "llm.control.apply",
        "llm.control.observation.task.list", "llm.control.observation.task.get",
        "llm.control.observation.task.transcript", "llm.control.task.cancel", "llm.control.task.fuse",
        "llm.control.diagnostics", "llm.control.diagnostics.capture",
    )

    fun mobileAvailable(operation: String) = operation in androidOperations

    fun catalog() = WorkbenchUiContract.request("llm.control.catalog")

    fun fuse(ref: String, reason: String, key: String): JSONObject =
        WorkbenchUiContract.cancel(ref, reason, key).put("operation", "llm.control.task.fuse")

    fun taskState(ref: String): JSONObject = WorkbenchUiContract.request("llm.control.diagnostics")
        .put("view", "task-state").put("execution_ref", WorkbenchUiContract.get(ref).getString("execution_ref"))

    fun errors(ref: String? = null): JSONObject = WorkbenchUiContract.request("llm.control.diagnostics")
        .put("view", "error-summary").put("limit", WorkbenchUiContract.PAGE_SIZE).apply {
            if (ref != null) put("execution_ref", WorkbenchUiContract.get(ref).getString("execution_ref"))
        }

    fun capture(ref: String?, window: String): JSONObject {
        val milliseconds = window.toIntOrNull()
        require(milliseconds != null && milliseconds in 1..1_800_000) { "workbench.ui.invalid_capture_window" }
        return WorkbenchUiContract.request("llm.control.diagnostics.capture")
            .put("action", if (ref == null) "arm-next-task" else "arm-task")
            .put("window_ms", milliseconds).put("profile_mode", "timing").apply {
                if (ref != null) put("execution_ref", WorkbenchUiContract.get(ref).getString("execution_ref"))
            }
    }

    fun captureState(value: JSONObject, request: JSONObject): String {
        WorkbenchUiContract.result(value, "llm.control.diagnostics.capture")
        require(value.getString("action") == request.getString("action") &&
            value.getLong("window_ms") == request.getLong("window_ms") && value.getString("profile_mode") == "timing" &&
            WorkbenchUiContract.optionalString(value, "execution_ref") == WorkbenchUiContract.optionalString(request, "execution_ref"))
        val state = value.getString("state")
        require(state in if (request.getString("action") == "arm-next-task") setOf("armed", "busy") else setOf("active", "busy"))
        return state
    }

    fun mutates(operation: String) = operation in setOf(
        "llm.control.apply", "llm.control.task.cancel", "llm.control.task.fuse",
        "llm.control.diagnostics.capture", "maintenance.run",
    )

    fun catalogCommands(result: JSONObject): List<JSONObject> {
        WorkbenchUiContract.result(result, "llm.control.catalog")
        require(result.getLong("catalog_revision") >= 1 && result.getLong("settings_revision") >= 1)
        val commands = result.getJSONArray("commands")
        require(commands.length() <= 64)
        return (0 until commands.length()).map { commands.getJSONObject(it) }.also { values ->
            require(values.map { it.getString("command_ref") }.distinct().size == values.size)
            values.forEach { require(it.getString("mode") in setOf("read", "mutate")); it.getBoolean("available") }
        }
    }
}

/** A process-local admission hold, not a task store or an execution authority. */
internal class WorkbenchMutationHold {
    data class Command(val sequence: Long, val scope: String, val operation: String,
                       val executionRef: String?, val idempotencyKey: String?)
    private var scope: String? = null
    private var sequence = 0L
    private var active: Command? = null
    private var unknown = false

    @Synchronized fun bind(value: String?) {
        if (scope == value) return
        scope = value; active = null; unknown = false
    }

    @Synchronized fun canBegin(value: String?) = value != null && value == scope && active == null

    @Synchronized fun begin(value: String, operation: String, payload: JSONObject): Command {
        check(canBegin(value))
        return Command(++sequence, value, operation,
            WorkbenchUiContract.optionalString(payload, "execution_ref"),
            WorkbenchUiContract.optionalString(payload, "caller_idempotency_key")).also { active = it; unknown = false }
    }

    @Synchronized fun complete(command: Command?) {
        if (command != null && command == active && !unknown) active = null
    }

    @Synchronized fun markUnknown(command: Command?) {
        if (command != null && command == active) unknown = true
    }

    @Synchronized fun unresolved(value: String?): Command? = active?.takeIf { unknown && it.scope == value }

    companion object { val process = WorkbenchMutationHold() }
}
