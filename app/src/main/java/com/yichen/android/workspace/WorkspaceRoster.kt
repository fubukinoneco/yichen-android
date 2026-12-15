package com.yichen.android.workspace

import org.json.JSONObject

/** Current-projection observation only. The Host still authorizes every conversation operation. */
internal class WorkspaceRoster private constructor(
    private val personId: String,
    private val hostDeviceId: String,
    private val hostWorkspaceId: String,
    val entries: List<Entry>,
) {
    data class Entry(
        val sourceDeviceId: String,
        val sourceWorkspaceId: String,
        val deviceName: String?,
        val actorId: String?,
        val displayName: String?,
        val accepting: Boolean,
        val isCurrentHost: Boolean,
    )

    val host: Entry? get() = entries.firstOrNull { it.isCurrentHost }

    fun find(sourceDeviceId: String, sourceWorkspaceId: String, actorId: String): Entry? =
        entries.firstOrNull {
            it.sourceDeviceId == sourceDeviceId && it.sourceWorkspaceId == sourceWorkspaceId && it.actorId == actorId
        }

    companion object {
        // PDI_PERSONAL_ROSTER_MAX_ENTRIES: four exact sources per licensed device, plus the Host.
        private const val MAX_ENTRIES = 32 * 4 + 1
        private const val MAX_WIRE_BYTES = 160_000
        private val actorIdPattern = Regex("[0-9a-f]{32}")

        fun read(data: JSONObject, personId: String, hostDeviceId: String, hostWorkspaceId: String): WorkspaceRoster =
            decode(data).also {
                if (it.personId != personId || it.hostDeviceId != hostDeviceId || it.hostWorkspaceId != hostWorkspaceId) {
                    WorkspaceProtocol.fail("source_mismatch")
                }
            }

        fun validateWire(data: JSONObject) {
            decode(data)
        }

        private fun decode(data: JSONObject): WorkspaceRoster {
            exact(data, "version", "host_source_ref", "audience", "history_coverage", "source_now_unix_ms", "entries")
            if (WorkspaceProtocol.integer(data, "version") != 1L || data.opt("audience") != "current_projection" ||
                data.opt("history_coverage") != "unknown" || WorkspaceProtocol.integer(data, "source_now_unix_ms") <= 0) invalid()
            val host = data.optJSONObject("host_source_ref")?.also(WorkspaceOriginProtocol::hostSource) ?: invalid()
            val person = host.getString("person_id")
            val hostDevice = host.getString("device_id")
            val hostWorkspace = host.getString("source_workspace_id")
            val rows = data.optJSONArray("entries") ?: invalid()
            if (rows.length() > MAX_ENTRIES) invalid()
            val entries = ArrayList<Entry>(rows.length())
            for (index in 0 until rows.length()) {
                val row = rows.optJSONObject(index) ?: invalid()
                exact(row, "source_ref", "device_name", "workspace_display_name", "is_current_host", "authorization", "connection", "beichen")
                val source = row.optJSONObject("source_ref")?.also(WorkspaceOriginProtocol::hostSource) ?: invalid()
                val device = source.getString("device_id")
                val workspace = source.getString("source_workspace_id")
                val isHost = device == hostDevice && workspace == hostWorkspace
                if (source.getString("person_id") != person || row.opt("authorization") != "authorized" ||
                    row.opt("is_current_host") != isHost) invalid()
                entries.lastOrNull()?.let { previous ->
                    // Rust orders the exact source tuple lexicographically by UTF-8.
                    if (previous.sourceDeviceId > device || (previous.sourceDeviceId == device &&
                            WorkspaceProtocol.compareUtf8(previous.sourceWorkspaceId, workspace) >= 0)) invalid()
                }
                val deviceName = if (row.isNull("device_name")) null else visibleName(row, "device_name")
                if (!row.isNull("workspace_display_name")) visibleName(row, "workspace_display_name")
                if (!row.isNull("connection")) {
                    WorkspaceOriginProtocol.connectionObservation(row.optJSONObject("connection") ?: invalid())
                }
                val ai = if (row.isNull("beichen")) null else row.optJSONObject("beichen") ?: invalid()
                if (ai == null) {
                    entries.add(Entry(device, workspace, deviceName, null, null, false, isHost))
                    continue
                }
                exact(ai, "actor_id", "display_name", "profile_revision", "accepting")
                val actorId = (ai.opt("actor_id") as? String)?.takeIf(actorIdPattern::matches) ?: invalid()
                val revision = ai.opt("profile_revision") as? String ?: invalid()
                if (revision.isEmpty() || revision.toByteArray(Charsets.UTF_8).size > 256 ||
                    revision.any { it.isISOControl() || WorkspaceOriginProtocol.contractWhitespace(it) }) invalid()
                val accepting = ai.opt("accepting") as? Boolean ?: invalid()
                entries.add(Entry(device, workspace, deviceName, actorId, visibleName(ai, "display_name"), accepting, isHost))
            }
            if (WorkspaceProtocol.canonical(data).toByteArray(Charsets.UTF_8).size > MAX_WIRE_BYTES) invalid()
            return WorkspaceRoster(person, hostDevice, hostWorkspace, entries)
        }

        private fun visibleName(data: JSONObject, key: String): String {
            val name = data.opt(key) as? String ?: invalid()
            if (name.codePointCount(0, name.length) > 128 || name.all(WorkspaceOriginProtocol::contractWhitespace) ||
                name.any { it.isISOControl() }) invalid()
            return name
        }

        private fun exact(data: JSONObject, vararg keys: String) {
            if (data.keys().asSequence().toSet() != keys.toSet()) invalid()
        }

        private fun invalid(): Nothing = WorkspaceProtocol.fail("protocol_invalid")
    }
}
