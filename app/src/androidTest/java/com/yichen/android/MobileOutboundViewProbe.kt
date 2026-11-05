package com.yichen.android

import android.content.Context
import android.content.ContextWrapper
import android.database.sqlite.SQLiteDatabase
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

internal object MobileOutboundViewProbe {
    fun run(context: Context, directory: File): JSONObject {
        val isolated = object : ContextWrapper(context) {
            override fun getFilesDir(): File = directory.apply { mkdirs() }
        }
        val type = Class.forName("com.yichen.android.HubOwner")
        val owner = type.getDeclaredConstructor(Context::class.java).apply { isAccessible = true }.newInstance(isolated)
        val store = type.getDeclaredField("conversationStore").apply { isAccessible = true }.get(owner) as ConversationStore
        val port = type.getDeclaredField("conversationTargetPort").apply { isAccessible = true }.get(owner) as MobileConversationTargetPort
        val apply = type.getDeclaredMethod("applyPoll", JSONObject::class.java).apply { isAccessible = true }
        val target = store.create("路由投递验证")
        val db = ConversationStore::class.java.getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store) as SQLiteDatabase
        fun changes() = db.rawQuery("SELECT total_changes()", null).use { it.moveToFirst(); it.getLong(0) }
        fun available(id: String) = JSONObject(port.resolve(id)).also {
            check(it.keys().asSequence().toSet() == setOf("schema_version", "available"))
            check(it.getString("schema_version") == "1.0")
        }.getBoolean("available")
        fun deliver(id: String, session: String) {
            val response = JSONObject().put("response_id", id).put("run_id", "route-view-run")
                .put("kind", "progress").put("metadata", JSONObject().put("mobile_outbound_intent_id", "intent-$id"))
                .put("reply_target", JSONObject().put("address", JSONObject().put("session_id", session)))
                .put("items", JSONArray().put(JSONObject().put("kind", "text").put("text", "正式主动汇报")))
            apply.invoke(owner, JSONObject().put("runs", JSONArray()).put("activity", JSONArray())
                .put("deliveries", JSONArray().put(JSONObject().put("response_id", id).put("consumer_id", "view-consumer")
                    .put("lease_id", "lease-$id").put("response", response))))
        }
        fun rejected(id: String): Boolean {
            val leases = type.getDeclaredField("pendingAcks").apply { isAccessible = true }.get(owner) as Map<*, *>
            val lease = checkNotNull(leases[id])
            return lease.javaClass.getDeclaredField("reject").apply { isAccessible = true }.getBoolean(lease)
        }
        try {
            check(!available(target.sessionId))
            port.bind(store)
            val before = changes()
            check(available(target.sessionId) && !available("missing-route-session") && !available(" "))
            check(changes() == before && store.find("missing-route-session") == null)
            deliver("accepted-route", target.sessionId)
            check(!rejected("accepted-route") && store.projection(target.sessionId).messages.size == 1)
            deliver("accepted-route", target.sessionId)
            check(store.projection(target.sessionId).messages.size == 1)
            store.hide(target.sessionId, "新对话")
            val beforeReject = changes()
            deliver("hidden-route", target.sessionId)
            deliver("missing-route", "missing-route-session")
            check(rejected("hidden-route") && rejected("missing-route"))
            check(changes() == beforeReject && store.find("missing-route-session") == null)
            check(store.find(target.sessionId)?.hidden == true && store.projection(target.sessionId).messages.size == 1)
            check(!available(target.sessionId))
            port.bind(null)
            check(!available(store.selected().sessionId))
        } finally {
            port.bind(null)
            store.close()
        }
        val reopened = ConversationStore(object : ContextWrapper(isolated) {
            override fun getFilesDir(): File = File(directory, "ui-locked")
        })
        try {
            check(reopened.find(target.sessionId)?.hidden == true)
            check(reopened.projection(target.sessionId).messages.size == 1)
            check(reopened.find("missing-route-session") == null)
        } finally { reopened.close() }
        return JSONObject().put("native_visibility_port_read_only", true)
            .put("durable_visible_delivery_deduplicated", true).put("hidden_unknown_rejected_without_restore", true)
            .put("rejected_lease_not_ack", true).put("identity_unbind_fail_closed", true)
            .put("reopen_preserves_acceptance_and_hidden_state", true)
            .put("scope", "actual_android_store_and_renderer_isolated_transport_no_model")
    }
}
