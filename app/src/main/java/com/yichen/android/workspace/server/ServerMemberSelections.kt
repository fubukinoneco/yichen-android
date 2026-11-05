package com.yichen.android.workspace.server

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Cached labels/selectors only. Native scoped metadata and a new authentication remain mandatory. */
internal class ServerMemberSelectionStore(context: Context) : ServerMemberSelections {
    private val preferences = context.applicationContext.getSharedPreferences("server_member_selections_v1", Context.MODE_PRIVATE)
    private fun key(partition: String) = serverHex(partition, 64)
    override fun load(partition: String): List<ServerMemberSelection> {
        val raw = preferences.getString(key(partition), null) ?: return emptyList()
        if (raw.toByteArray(Charsets.UTF_8).size > 64 * 1024) serverInvalid("server_member.selection_store_invalid")
        val rows = JSONArray(raw)
        if (rows.length() > 16) serverInvalid("server_member.selection_store_invalid")
        val result = (0 until rows.length()).map {
            val row = rows.getJSONObject(it)
            ServerMemberProtocol.keys(row, setOf("server_id", "workspace_id", "label"))
            ServerMemberSelection(ServerMemberProtocol.hex(row, "server_id"), ServerMemberProtocol.hex(row, "workspace_id"),
                ServerMemberProtocol.text(row, "label", 128))
        }
        if (result.map { it.serverId to it.workspaceId }.distinct().size != result.size) serverInvalid("server_member.selection_store_invalid")
        return result
    }
    override fun remember(partition: String, selection: ServerMemberSelection): List<ServerMemberSelection> {
        serverHex(selection.serverId); serverHex(selection.workspaceId); ServerMemberProtocol.validateText(selection.label, 128)
        val previous = load(partition)
        val existing = previous.indexOfFirst { it.serverId == selection.serverId && it.workspaceId == selection.workspaceId }
        if (existing < 0 && previous.size >= 16) serverInvalid("server_member.selection_capacity")
        val result = if (existing < 0) previous + selection else previous.mapIndexed { index, value -> if (index == existing) selection else value }
        val rows = JSONArray()
        result.forEach { rows.put(JSONObject().put("server_id", it.serverId).put("workspace_id", it.workspaceId).put("label", it.label)) }
        if (!preferences.edit().putString(key(partition), rows.toString()).commit()) serverInvalid("server_member.selection_store_unavailable")
        return result
    }
}
