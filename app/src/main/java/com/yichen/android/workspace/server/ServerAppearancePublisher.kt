package com.yichen.android.workspace.server

import org.json.JSONObject

internal data class ServerAppearanceSource(val assets: Map<String, Long>, val current: () -> Boolean,
    val invoke: (String?) -> JSONObject)

internal data class ServerAppearancePublication(val contentVersion: String? = null, val published: Boolean = false,
    val error: String? = null)

internal interface ServerAppearancePort {
    fun selectedSource(session: ServerMemberSession): ServerAppearanceSource?
}

/** One bounded pass on the member owner's separate, finite appearance lane. */
internal object ServerAppearancePublisher {
    fun publish(session: ServerMemberSession, port: ServerAppearancePort, current: () -> Boolean): ServerAppearancePublication {
        var version: String? = null
        return try {
            ServerMemberDiagnostics.stage("owner_operation") {
                val source = port.selectedSource(session) ?: return@stage ServerAppearancePublication()
                fun live() = current() && source.current()
                if (!live()) return@stage ServerAppearancePublication()
                val summary = source.invoke(null)
                check(live()) { "server_member.source_changed" }
                ServerMemberProtocol.keys(summary, setOf("content_version", "published", "missing_asset_ids"))
                val selectedVersion = ServerMemberProtocol.hex(summary, "content_version", 64)
                val published = ServerMemberProtocol.boolean(summary, "published")
                val missing = summary.getJSONArray("missing_asset_ids")
                require(missing.length() <= 512 && (!published || missing.length() == 0))
                val ids = (0 until missing.length()).map { index -> serverHex(missing.getString(index)) }
                require(ids.distinct().size == ids.size && ids.all { it in source.assets })
                check(live()) { "server_member.source_changed" }
                version = selectedVersion
                if (!published && ids.isNotEmpty()) {
                    // A completed PNG is still pending until a later metadata pass confirms the manifest.
                    val uploaded = source.invoke(ids.first())
                    check(live()) { "server_member.source_changed" }
                    ServerMemberProtocol.keys(uploaded, setOf("content_version", "asset_id", "completed", "byte_length"))
                    require(ServerMemberProtocol.hex(uploaded, "content_version", 64) == version &&
                        ServerMemberProtocol.hex(uploaded, "asset_id") == ids.first())
                    ServerMemberProtocol.boolean(uploaded, "completed")
                    require(ServerMemberProtocol.number(uploaded, "byte_length", true) == source.assets.getValue(ids.first()))
                }
                ServerAppearancePublication(version, published)
            }
        } catch (failure: Exception) {
            ServerAppearancePublication(version, error = (failure as? ServerMemberException)?.code ?: "server_member.operation_failed")
        }
    }
}
