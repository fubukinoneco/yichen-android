package com.yichen.android

import android.content.Context
import android.graphics.Bitmap
import android.util.Base64
import com.yichen.android.workspace.WorkspaceOriginProtocol
import com.yichen.android.workspace.WorkspaceProtocol
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File

/** A per-message public appearance snapshot, never personal birthday or introduction. */
internal object WorkspaceHumanProfile {
    fun clientVersion(request: JSONObject): String = WorkspaceOriginProtocol.humanProfileVersion(request)

    fun actorId(identity: JSONObject, credential: JSONObject, clientVersion: String = WorkspaceProtocol.CLIENT_VERSION): String {
        require(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
            !identity.optBoolean("native_identity_unknown")) { "workspace.identity_unavailable" }
        require(credential.getLong("native_generation") == identity.getLong("generation") &&
            credential.getString("person_id") == identity.getString("formal_person_id") &&
            credential.getString("device_id") == identity.getString("device_id") &&
            credential.getString("native_principal_id") == identity.getString("native_principal_id")) { "workspace.scope_changed" }
        return WorkspaceOriginProtocol.nativeHumanActor(credential, clientVersion)
    }

    fun read(context: Context, identity: JSONObject, credential: JSONObject,
             clientVersion: String = WorkspaceProtocol.CLIENT_VERSION): JSONObject {
        val actor = actorId(identity, credential, clientVersion)
        val directory = File(identity.getString("identity_directory"), "mobile_runtime").canonicalFile
        val values = if (!directory.exists()) PersonalProfileValues()
            else PersonalProfileStore(context, directory).snapshot().values
        return JSONObject().put("actor_id", actor)
            .put("actor_kind", "human")
            .put("display_name", values.nickname.takeIf { it.isNotBlank() }
                ?: identity.getString("display_name"))
            .put("source_device_id", credential.getString("device_id"))
            .put("source_workspace_id", credential.getString("source_workspace_id"))
            .put("avatar_data_url", thumbnail(values.avatar) ?: JSONObject.NULL)
    }

    private fun thumbnail(source: String?): String? {
        val decoded = MobilePersonaAvatarPicker.preview(source) ?: return null
        try {
            for (size in listOf(128, 64)) {
                val scaled = Bitmap.createScaledBitmap(decoded, size, size, true)
                try {
                    val output = ByteArrayOutputStream()
                    check(scaled.compress(Bitmap.CompressFormat.PNG, 100, output))
                    val bytes = output.toByteArray()
                    if (bytes.size <= 32_768) return "data:image/png;base64," + Base64.encodeToString(bytes, Base64.NO_WRAP)
                } finally { if (scaled !== decoded) scaled.recycle() }
            }
            return null
        } finally { decoded.recycle() }
    }
}
