package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** The native list uses the same identifiers as the runtime Skill and MCP owners. */
internal class SkillProjection private constructor(
    val tools: SequenceProjection,
    val mcps: List<McpService>,
    val skills: List<Entry>,
    private val directToolIds: Set<String>,
) {
    data class Entry(val id: String, val title: String, val value: JSONObject, val searchText: String) {
        val description: String get() = (value.opt("description") as? String).orEmpty()
        fun matches(rawQuery: String) = normalizeQuery(rawQuery) in searchText
    }

    data class McpService(val entry: Entry, val tools: List<Entry>) {
        val id: String get() = entry.id
        val title: String get() = entry.title
        val value: JSONObject get() = entry.value
        val configured: Boolean = value.getBoolean("configured")
    }

    data class McpMatch(val service: McpService, val tools: List<Entry>)

    val skillsBySource = skills.groupBy { it.value.getString("source") }.let { groups ->
        SKILL_SOURCES.associateWith { groups[it].orEmpty() }
    }

    fun isDirectTool(tool: SequenceProjection.Tool) = tool.id in directToolIds

    fun hasFlow(skill: Entry) = skill.value.optJSONObject("flow")?.optString("status") == "available"

    fun mcpMatches(rawQuery: String): List<McpMatch> = mcps.mapNotNull { service ->
        if (service.entry.matches(rawQuery)) McpMatch(service, service.tools)
        else service.tools.filter { it.matches(rawQuery) }.takeIf { it.isNotEmpty() }?.let { McpMatch(service, it) }
    }

    fun skillDefinitionRequest(entry: Entry): JSONObject {
        require(skills.any { it === entry })
        return JSONObject().put("skill_id", entry.id).put("expected_source", entry.value.getString("source"))
            .put("expected_version", entry.value.getString("version"))
    }

    fun verifySkillDefinition(entry: Entry, result: JSONObject): JSONObject {
        require(skills.any { it === entry } && result.opt("skill_id") == entry.id)
        for (key in listOf("source", "version", "state")) require(result.opt(key) == entry.value.opt(key))
        return result
    }

    companion object {
        val SKILL_SOURCES = listOf("official", "user", "managed")

        fun normalizeQuery(value: String) = value.trim().lowercase(Locale.ROOT)

        fun parse(snapshot: JSONObject): SkillProjection {
            // Reuse the original placement, search and exact schema checks for Tools only.
            val registry = snapshot.getJSONObject("registry")
            val tools = SequenceProjection.parse(JSONObject().put("registry", registry).put("protocols", JSONArray()))
            val direct = registry.getJSONArray("d0_capability_ids").let { ids ->
                (0 until ids.length()).map(ids::getString).toSet()
            }
            fun entries(array: JSONArray, idKey: String, terms: (JSONObject) -> List<String> = { emptyList() }): List<Entry> {
                val seen = mutableSetOf<String>()
                return SequenceProjection.objects(array).map { raw ->
                    val value = JSONObject(raw.toString())
                    val id = requireNotNull(value.get(idKey) as? String)
                    require(id.isNotBlank() && seen.add(id))
                    val title = (value.opt("display_name") as? String).orEmpty().ifBlank { id }
                    val search = (listOf(id, title, (value.opt("description") as? String).orEmpty()) + terms(value))
                        .joinToString("\n").lowercase(Locale.ROOT)
                    Entry(id, title, value, search)
                }
            }
            val mcps = entries(snapshot.getJSONArray("mcp"), "mcp_id").map { service ->
                McpService(service, entries(service.value.getJSONArray("tools"), "tool_ref"))
            }
            val skills = entries(snapshot.getJSONArray("skills"), "skill_id") { value ->
                val source = value.getString("source").also { require(it in SKILL_SOURCES) }
                val flow = value.optJSONObject("flow")?.optJSONArray("nodes")
                listOf(source, value.getString("version")) + flow?.let {
                    SequenceProjection.objects(it).flatMap { node -> listOfNotNull(node.opt("id") as? String, node.opt("title") as? String) }
                }.orEmpty()
            }
            return SkillProjection(tools, mcps, skills, direct)
        }
    }
}
