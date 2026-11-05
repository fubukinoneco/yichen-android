package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** View-only indexes over one original registry snapshot, not a second registry. */
internal class SequenceProjection private constructor(
    val generation: Long,
    val packages: Map<String, Package>,
    val tools: Map<String, Tool>,
    val protocols: List<Protocol>,
    private val roots: List<String>,
    private val children: Map<String, List<String>>,
    private val packageTools: Map<String, List<String>>,
    private val unassigned: List<String>,
) {
    data class Package(val id: String, val parentId: String?, val title: String,
        val description: String, val definition: JSONObject, val searchText: String)
    data class Tool(val id: String, val packageId: String?, val title: String,
        val description: String, val definitionHash: String, val definition: JSONObject, val searchText: String)
    data class Protocol(val id: String, val title: String, val description: String,
        val definition: JSONObject, val searchText: String)
    sealed class Entry {
        data class PackageEntry(val value: Package) : Entry()
        data class ToolEntry(val value: Tool) : Entry()
    }
    data class Batch<T>(val values: List<T>, val remaining: Int)

    class Selection internal constructor(
        private val source: SequenceProjection,
        val query: String,
        private val packageIds: Set<String>,
        private val toolIds: Set<String>,
        val protocols: List<Protocol>,
    ) {
        private val counts = mutableMapOf<String, Int>().apply {
            for (id in toolIds) {
                var cursor = source.tools.getValue(id).packageId
                while (cursor != null && cursor in source.packages) {
                    this[cursor] = getOrDefault(cursor, 0) + 1
                    cursor = source.packages.getValue(cursor).parentId
                }
            }
        }
        val toolCount: Int get() = toolIds.size
        val packageCount: Int get() = packageIds.size
        fun roots() = source.roots.filter { it in packageIds }
        fun unassigned() = source.unassigned.filter { it in toolIds }.map { source.tools.getValue(it) }
        fun entries(packageId: String): List<Entry> =
            source.children[packageId].orEmpty().filter { it in packageIds }
                .map { Entry.PackageEntry(source.packages.getValue(it)) } +
                source.packageTools[packageId].orEmpty().filter { it in toolIds }
                    .map { Entry.ToolEntry(source.tools.getValue(it)) }

        fun toolCount(packageId: String): Int = counts.getOrDefault(packageId, 0)
    }

    fun select(rawQuery: String): Selection {
        val query = rawQuery.trim().lowercase(Locale.ROOT)
        if (query.isEmpty()) return Selection(this, query, packages.keys, tools.keys, protocols)
        val retainedPackages = linkedSetOf<String>()
        val retainedTools = linkedSetOf<String>()
        val wholeBranches = linkedSetOf<String>()
        fun retainAncestors(id: String?) {
            var cursor = id
            while (cursor != null && cursor in packages && retainedPackages.add(cursor)) {
                cursor = packages.getValue(cursor).parentId
            }
        }
        packages.values.filter { query in it.searchText }.forEach { item ->
            retainAncestors(item.id)
            val pending = ArrayDeque<String>()
            pending.add(item.id)
            while (pending.isNotEmpty()) {
                val id = pending.removeLast()
                if (wholeBranches.add(id)) {
                    retainedPackages.add(id)
                    retainedTools.addAll(packageTools[id].orEmpty())
                    children[id].orEmpty().forEach(pending::add)
                }
            }
        }
        tools.values.filter { query in it.searchText }.forEach {
            retainedTools.add(it.id)
            retainAncestors(it.packageId)
        }
        return Selection(this, query, retainedPackages, retainedTools,
            protocols.filter { query in it.searchText })
    }

    fun toolDefinitionRequest(tool: Tool): JSONObject {
        require(tools[tool.id] === tool && tool.definitionHash.isNotBlank())
        return JSONObject().put("capability_id", tool.id).put("expected_generation", generation)
            .put("expected_definition_hash", tool.definitionHash)
    }

    fun verifiedToolDefinition(tool: Tool, response: JSONObject): JSONObject {
        require(tools[tool.id] === tool)
        require(response.opt("capability_id") == tool.id)
        require(integer(response.opt("registry_generation")) == generation)
        require(response.opt("definition_hash") == tool.definitionHash)
        val definition = response.getJSONObject("definition")
        require(definition.opt("capability_id") == tool.id)
        val projectedFields = listOf("llm_name", "description", "package_id", "exposure_mode", "access_profile",
            "side_effect", "enabled", "llm_callable", "canonical_action_ref", "prerequisite_kind", "behavior_path")
        projectedFields.forEach { field ->
            if (tool.definition.has(field)) {
                require(definition.has(field) && sameJson(tool.definition.get(field), definition.get(field)))
            }
        }
        require(definition.getJSONObject("input_schema").opt("type") == "object")
        require(definition.has("output_schema"))
        if (!definition.isNull("output_schema")) require(definition.getJSONObject("output_schema").opt("type") == "object")
        return JSONObject(definition.toString())
    }

    companion object {
        const val BATCH_SIZE = 12
        fun <T> batch(values: List<T>, count: Int): Batch<T> {
            val size = count.coerceAtLeast(0).coerceAtMost(values.size)
            return Batch(values.take(size), values.size - size)
        }

        fun parse(value: JSONObject): SequenceProjection {
            val snapshot = JSONObject(value.toString())
            val registry = snapshot.getJSONObject("registry")
            val generation = integer(registry.get("generation"))
            require(generation > 0)
            val directory = registry.optJSONObject("disclosure_directory")
            val originals = objects(registry.getJSONArray("tools"))
            val cards = if (directory == null) originals else objects(directory.getJSONArray("tools")) +
                originals.filter { it.optString("exposure_mode") != "discoverable" }
            val displayedPackages = objects((directory ?: registry).getJSONArray("packages")).toMutableList()
            if (directory != null) {
                val originalPackages = objects(registry.getJSONArray("packages")).associateBy { identifier(it, "package_id") }
                val retained = displayedPackages.map { identifier(it, "package_id") }.toMutableSet()
                for (tool in originals.filter { it.optString("exposure_mode") != "discoverable" }) {
                    var parent = optionalIdentifier(tool, "package_id")
                    while (parent != null && retained.add(parent)) {
                        val definition = originalPackages[parent] ?: break
                        displayedPackages.add(definition)
                        parent = optionalIdentifier(definition, "parent_package_id")
                    }
                }
            }
            val packages = linkedMapOf<String, Package>()
            displayedPackages.forEach { definition ->
                val id = identifier(definition, "package_id")
                require(id !in packages)
                val parentId = optionalIdentifier(definition, "parent_package_id")
                val title = nonBlank(definition, "display_name", id)
                val description = definition.optString("description")
                packages[id] = Package(id, parentId, title, description, definition,
                    searchable(id, title, description))
            }
            // A malformed parent cycle is rejected, never recursively rendered or invented as a package.
            val checked = mutableSetOf<String>()
            for (id in packages.keys) {
                var cursor: String? = id
                val path = linkedSetOf<String>()
                while (cursor != null && cursor in packages && cursor !in checked) {
                    require(path.add(cursor))
                    cursor = packages.getValue(cursor).parentId
                }
                checked.addAll(path)
            }
            val roots = packages.values.filter { it.parentId !in packages }.map { it.id }
            val children = packages.values.filter { it.parentId in packages }.groupBy { it.parentId!! }
                .mapValues { (_, values) -> values.map { it.id } }
            val tools = linkedMapOf<String, Tool>()
            val originalTools = linkedMapOf<String, JSONObject>()
            originals.forEach { definition ->
                val id = identifier(definition, "capability_id")
                require(id !in originalTools)
                originalTools[id] = definition
            }
            cards.forEach { card ->
                val id = identifier(card, "capability_id")
                val definition = originalTools.getValue(id)
                require(card.opt("definition_hash") == definition.opt("definition_hash"))
                require(id !in tools)
                val title = nonBlank(definition, "display_name", nonBlank(definition, "llm_name", id))
                val description = definition.optString("description")
                tools[id] = Tool(id, optionalIdentifier(card, "package_id"), title, description,
                    definition.optString("definition_hash"), definition, searchable(id, title, description,
                        definition.opt("llm_name"), card.opt("behavior_path"),
                        definition.opt("exposure_mode"), definition.opt("access_profile")))
            }
            val packageTools = tools.values.filter { it.packageId in packages }.groupBy { it.packageId!! }
                .mapValues { (_, values) -> values.map { it.id } }
            val unassigned = tools.values.filter { it.packageId !in packages }.map { it.id }
            val protocolIds = mutableSetOf<String>()
            val protocols = objects(snapshot.getJSONArray("protocols")).map { definition ->
                val id = identifier(definition, "protocol_id")
                require(protocolIds.add(id))
                val title = nonBlank(definition, "protocol_name", id)
                val description = definition.optString("description")
                val nodes = objects(definition.getJSONArray("nodes"))
                val nodeIds = mutableSetOf<String>()
                nodes.forEach { node ->
                    require(nodeIds.add(identifier(node, "node_id")))
                    identifier(node, "node_type")
                    identifier(node, "title")
                }
                objects(definition.getJSONArray("bindings")).forEach { binding ->
                    require(identifier(binding, "from_node") in nodeIds)
                    require(identifier(binding, "to_node") in nodeIds)
                }
                Protocol(id, title, description, definition, searchable(id, title, description,
                    nodes.map { listOf(it.opt("node_id"), it.opt("title")) }))
            }
            return SequenceProjection(generation, packages, tools, protocols, roots, children, packageTools, unassigned)
        }

        fun objects(value: JSONArray): List<JSONObject> = (0 until value.length()).map(value::getJSONObject)
        private fun identifier(value: JSONObject, field: String): String {
            val id = value.get(field)
            require(id is String && id.isNotBlank())
            return id
        }
        private fun optionalIdentifier(value: JSONObject, field: String): String? =
            if (!value.has(field) || value.isNull(field)) null else identifier(value, field)
        private fun nonBlank(value: JSONObject, field: String, fallback: String): String =
            value.optString(field).takeIf { it.isNotBlank() } ?: fallback
        private fun searchable(vararg values: Any?) = values.joinToString("\n").lowercase(Locale.ROOT)
        private fun integer(value: Any?): Long {
            require(value is Byte || value is Short || value is Int || value is Long)
            return (value as Number).toLong()
        }
        private fun sameJson(left: Any?, right: Any?): Boolean = when {
            left is JSONArray && right is JSONArray -> left.length() == right.length() &&
                (0 until left.length()).all { sameJson(left.get(it), right.get(it)) }
            left is JSONObject && right is JSONObject -> left.length() == right.length() &&
                left.keys().asSequence().all { right.has(it) && sameJson(left.get(it), right.get(it)) }
            else -> left == right
        }
    }
}
