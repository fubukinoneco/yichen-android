package com.yichen.android

import org.json.JSONObject
import org.json.JSONTokener

/** Draft-only projections. Reads never migrate a saved channel or model. */
internal object OpenAIChannelSettings {
    val apiVariants = listOf("", "responses", "openai_chat_completions")
    private val requiredEfforts = listOf("low", "medium", "high", "xhigh", "max")
    private val optionalEfforts = listOf("none") + requiredEfforts
    private val genericEfforts = listOf("none", "minimal") + requiredEfforts
    private val requiredFamilies = setOf("gpt-6-astra", "gpt-6.1-sol")
    private val optionalFamilies = setOf("gpt-6.1-terra", "gpt-6-sol", "gpt-6-luna")

    enum class Problem { JSON_OBJECT, REASONING_OBJECT, CONFLICTING_EFFORTS, INVALID_EFFORT, UNSUPPORTED_EFFORT }

    data class Reasoning(
        val parameters: JSONObject?,
        val enabled: Boolean = false,
        val effort: String = "medium",
        val problem: Problem? = null,
    )

    class InvalidParameters(val problem: Problem) : IllegalArgumentException(problem.name)

    fun appliesTo(adapter: String, role: String): Boolean = adapter == "openai" && role in setOf("chat", "vision")

    fun apiVariant(options: JSONObject?): String = when (val value = options?.opt("api_variant")) {
        null, JSONObject.NULL -> ""
        is String -> value
        else -> value.toString()
    }

    fun saveApiVariant(options: JSONObject, value: String, changed: Boolean): JSONObject {
        require(value in apiVariants) { "openai.api_variant_invalid" }
        return JSONObject(options.toString()).apply {
            if (changed) {
                if (value.isEmpty()) remove("api_variant") else put("api_variant", value)
            }
        }
    }

    private fun family(model: String) = model.trim().replace(Regex("-\\d{4}-\\d{2}-\\d{2}$"), "")

    fun hasKnownProfile(model: String): Boolean = family(model) in requiredFamilies + optionalFamilies

    fun efforts(model: String): List<String> = when (family(model)) {
        in requiredFamilies -> requiredEfforts
        in optionalFamilies -> optionalEfforts
        else -> genericEfforts
    }

    fun readReasoning(text: String): Reasoning {
        val parameters = try {
            val tokens = JSONTokener(text)
            val value = tokens.nextValue()
            if (value !is JSONObject || tokens.nextClean() != '\u0000') throw IllegalArgumentException()
            value
        } catch (_: Exception) { return Reasoning(null, problem = Problem.JSON_OBJECT) }
        val reasoning = parameters.optJSONObject("reasoning")
        if (parameters.has("reasoning") && reasoning == null)
            return Reasoning(null, problem = Problem.REASONING_OBJECT)
        val nested = reasoning?.has("effort") == true
        val legacy = parameters.has("reasoning_effort")
        if (nested && legacy && reasoning!!.opt("effort") != parameters.opt("reasoning_effort"))
            return Reasoning(null, problem = Problem.CONFLICTING_EFFORTS)
        val effort = if (nested) reasoning!!.opt("effort") else if (legacy) parameters.opt("reasoning_effort") else null
        if ((nested || legacy) && (effort !is String || effort.isBlank()))
            return Reasoning(null, problem = Problem.INVALID_EFFORT)
        return Reasoning(parameters, nested || legacy, effort as? String ?: "medium")
    }

    fun validateReasoning(model: String, text: String): Reasoning {
        val state = readReasoning(text)
        return if (state.problem == null && state.enabled && hasKnownProfile(model) && state.effort !in efforts(model))
            state.copy(problem = Problem.UNSUPPORTED_EFFORT) else state
    }

    fun writeReasoning(text: String, enabled: Boolean, effort: String = "medium"): String {
        val state = readReasoning(text)
        val parameters = state.parameters ?: throw InvalidParameters(state.problem!!)
        if (enabled && effort.isBlank()) throw InvalidParameters(Problem.INVALID_EFFORT)
        parameters.remove("reasoning_effort")
        val reasoning = parameters.optJSONObject("reasoning")
        if (reasoning != null) {
            reasoning.remove("effort")
            if (enabled) reasoning.put("effort", effort)
        } else if (enabled) parameters.put("reasoning", JSONObject().put("effort", effort))
        return parameters.toString(2)
    }
}
