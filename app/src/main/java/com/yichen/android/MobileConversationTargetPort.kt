package com.yichen.android

import org.json.JSONObject

// This boundary exposes visibility only, never messages or a create/unhide operation.
class MobileConversationTargetPort internal constructor() {
    private var store: ConversationStore? = null

    @Synchronized internal fun bind(value: ConversationStore?) {
        store = value
    }

    @Synchronized fun resolve(sessionId: String): String {
        val available = if (sessionId.isBlank() || sessionId.length > 128) false else {
            try { store?.find(sessionId)?.hidden == false } catch (_: Exception) { false }
        }
        return JSONObject().put("schema_version", "1.0").put("available", available).toString()
    }
}
