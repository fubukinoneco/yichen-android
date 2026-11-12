package com.yichen.android

import org.json.JSONObject

internal data class ChatProgress(val phase: String, val status: String,
    val toolName: String? = null, val toolCallId: String? = null) {
    companion object {
        fun from(item: JSONObject): ChatProgress {
            val phase = item.optString("phase", "status")
            val status = item.getString("status")
            require(phase in setOf("status", "thinking", "tool_call", "tool_result", "tool_confirmation", "tool_skipped", "budget"))
            require(status in setOf("progress", "notice", "success", "warning", "error"))
            val name = item.optString("tool_name").takeIf { it.isNotBlank() && it != "null" }
            val call = item.optString("tool_call_id").takeIf { it.isNotBlank() && it != "null" }
            val tool = phase in setOf("tool_call", "tool_result", "tool_confirmation", "tool_skipped")
            require(if (tool) name != null && call != null && name.length <= 256 && call.length <= 256
                else name == null && call == null)
            return ChatProgress(phase, status, name, call)
        }
    }
}

internal data class ConversationReasoning(val text: String, val invocationId: String, val scope: String,
    val toolCallIds: List<String>, val observedAtUnixMs: Long, val truncated: Boolean)

internal data class ConversationDebugEntry(val runId: String, val inboundEventId: String,
    val publicText: List<String>, val reasoning: ConversationReasoning)

internal data class ConversationDebugProjection(val revision: Long, val enabled: Boolean, val sessionId: String?,
    val runIds: List<String>, val items: List<ConversationDebugEntry>, val truncated: Boolean) {
    companion object {
        private val identifier = Regex("[A-Za-z0-9_][A-Za-z0-9_.:-]{0,159}")
        fun from(value: JSONObject): ConversationDebugProjection {
            fun id(raw: Any?): String = (raw as? String)?.also { require(identifier.matches(it)) }
                ?: error("Invalid conversation debug identifier")
            fun strings(source: JSONObject, key: String, identifiers: Boolean = false): List<String> {
                val array = source.getJSONArray(key)
                return (0 until array.length()).map { index ->
                    if (identifiers) id(array.get(index)) else array.get(index) as? String
                        ?: error("Invalid conversation debug text")
                }
            }
            val revision = value.get("revision")
            require((revision is Int || revision is Long) && (revision as Number).toLong() >= 0)
            val enabled = value.get("cot_enabled") as? Boolean ?: error("Invalid conversation debug flag")
            val truncated = value.get("cot_truncated") as? Boolean ?: error("Invalid conversation debug flag")
            val session = value.opt("session_id").takeUnless { it == null || it == JSONObject.NULL }?.let {
                (it as? String)?.also { text -> require(text.length in 1..128) }
                    ?: error("Invalid conversation debug session")
            }
            val runs = strings(value, "run_ids", identifiers = true)
            require(runs.size <= 64 && runs.distinct().size == runs.size)
            val array = value.getJSONArray("items")
            val items = (0 until array.length()).map { index ->
                val item = array.getJSONObject(index)
                val reasoning = item.getJSONObject("reasoning")
                val text = reasoning.get("text") as? String ?: error("Invalid conversation debug text")
                require(text.isNotEmpty() && text.toByteArray(Charsets.UTF_8).size <= 16 * 1024)
                val scope = reasoning.getString("scope")
                val calls = strings(reasoning, "tool_call_ids", identifiers = true)
                require(calls.size <= 64 && calls.distinct().size == calls.size &&
                    ((scope == "tool_round" && calls.isNotEmpty()) || (scope == "reply" && calls.isEmpty())))
                val observed = reasoning.get("observed_at_unix_ms")
                require((observed is Int || observed is Long) && (observed as Number).toLong() > 0)
                ConversationDebugEntry(id(item.get("run_id")), id(item.get("inbound_event_id")),
                    strings(item, "public_text"), ConversationReasoning(text, id(reasoning.get("invocation_id")),
                        scope, calls, (observed as Number).toLong(), reasoning.get("truncated") as? Boolean
                            ?: error("Invalid conversation debug flag")))
            }
            require(items.all { it.runId in runs } && (enabled || items.isEmpty()))
            return ConversationDebugProjection((revision as Number).toLong(), enabled, session, runs, items, truncated)
        }
    }
}

private class ConversationDebugCandidate(val entry: ConversationDebugEntry,
    scrubReasoningText: (String) -> String, normalizePublicText: (String) -> String) {
    val sizedReasoning by lazy(LazyThreadSafetyMode.NONE) {
        val safe = entry.reasoning.copy(text = scrubReasoningText(entry.reasoning.text))
        safe to safe.text.toByteArray(Charsets.UTF_8).size
    }
    private val publicText by lazy(LazyThreadSafetyMode.NONE) {
        entry.publicText.map { raw -> lazy(LazyThreadSafetyMode.NONE) { normalizePublicText(raw) } }
    }
    fun matchesText(text: String) = publicText.any { it.value == text }
}

internal fun decorateConversationReasoning(messages: List<ChatMessage>, entries: List<ConversationDebugEntry>,
    scrubReasoningText: (String) -> String = { it }, normalizePublicText: (String) -> String): List<ChatMessage> {
    // Index exact correlations in wire order; text work is lazy and shared by rows in this render.
    val tools = mutableMapOf<Pair<String, String>, MutableList<ConversationDebugCandidate>>()
    val replies = mutableMapOf<Pair<String, String>, MutableList<ConversationDebugCandidate>>()
    for (entry in entries) {
        val candidate = ConversationDebugCandidate(entry, scrubReasoningText, normalizePublicText)
        when (entry.reasoning.scope) {
            "tool_round" -> for (id in entry.reasoning.toolCallIds) {
                tools.getOrPut(entry.runId to id) { mutableListOf() }.add(candidate)
            }
            "reply" -> replies.getOrPut(entry.runId to entry.inboundEventId) { mutableListOf() }.add(candidate)
        }
    }
    val seen = mutableSetOf<Pair<String, String>>()
    return messages.map { message ->
        val runId = message.sourceRunId
        val progress = message.progress
        val candidates = when {
            runId == null -> null
            progress?.phase == "tool_call" -> progress.toolCallId?.let { tools[runId to it] }
            message.role == MessageRole.HUB && progress == null ->
                message.sourceInboundEventId?.let { replies[runId to it] }
            else -> null
        }
        var remaining = 64 * 1024
        val reasoning = candidates?.mapNotNull { candidate ->
            val key = candidate.entry.runId to candidate.entry.reasoning.invocationId
            if (key in seen || (progress == null && !candidate.matchesText(message.text))) return@mapNotNull null
            val (item, size) = candidate.sizedReasoning
            if (size > remaining) return@mapNotNull null
            seen.add(key)
            remaining -= size
            item
        }.orEmpty()
        if (message.reasoning == reasoning) message else message.copy(reasoning = reasoning)
    }
}

internal object ActivityPresentation {
    fun phaseLabel(phase: String): Int = when (phase) {
        "normalizing" -> R.string.status_normalizing
        "loading_context" -> R.string.status_loading_context
        "rendering_prompt" -> R.string.status_rendering_prompt
        "calling_model" -> R.string.status_thinking
        "processing_model_output" -> R.string.status_processing_model
        "executing_tool" -> R.string.status_executing_tool
        "processing_tool_result" -> R.string.status_processing_tool
        "finalizing", "persisting" -> R.string.status_persisting
        else -> R.string.status_running
    }

    fun progressLabel(progress: ChatProgress): Int = when (progress.phase) {
        "thinking" -> R.string.status_thinking_record
        "tool_call" -> R.string.status_tool_call_record
        "tool_confirmation" -> R.string.status_tool_waiting_confirmation
        "tool_skipped" -> R.string.status_tool_skipped
        "tool_result" -> if (progress.status == "success") R.string.status_tool_complete else R.string.status_tool_incomplete
        "budget" -> R.string.status_budget
        else -> R.string.status_notice
    }

    fun pollDelay(unchanged: Int, foreground: Boolean, more: Boolean): Long = when {
        more -> 750L
        !foreground -> 4000L
        unchanged >= 4 -> 2000L
        unchanged >= 2 -> 1500L
        else -> 750L
    }
}
