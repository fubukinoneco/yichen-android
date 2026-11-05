package com.yichen.android.workspace

import com.yichen.android.MobilePixelSource
import org.json.JSONObject

/** Typed native-only path; raw assets never enter a component JSON invocation. */
internal interface WorkspaceAppearancePort {
    fun prepareRecovery(binding: WorkspaceTransport.AppearanceTransportBinding): JSONObject =
        JSONObject().put("available", false)
    fun decodeRecovery(binding: WorkspaceTransport.AppearanceTransportBinding, preparedHandle: String,
        response: JSONObject): JSONObject = throw WorkspaceException("workspace.appearance_recovery_unavailable")
    fun selectedSource(): MobilePixelSource?
    fun invoke(binding: WorkspaceTransport.AppearanceTransportBinding, source: MobilePixelSource,
        operation: String, payload: JSONObject): JSONObject
    fun transport(binding: WorkspaceTransport.AppearanceTransportBinding, retire: Boolean): JSONObject
    fun closeSession(sessionHandle: String): JSONObject
    fun upload(binding: WorkspaceTransport.AppearanceTransportBinding, source: MobilePixelSource,
        taskHandle: String, assetId: String): JSONObject
}
