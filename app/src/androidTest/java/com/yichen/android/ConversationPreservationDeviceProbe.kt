package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.ContextWrapper
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Explains one append; never replaces the lost original baseline. */
internal object ConversationPreservationDeviceProbe {
    class Failure(val code: String) : RuntimeException(code)

    private const val OLD_SESSION = "android-local-104"
    private const val NEW_SESSION = "android-local-105"
    private const val SOURCE_RUN = "run_b64cd96c9f694b129481ff97368c1c75"
    private const val NEW_OWNER = "run_6ec2094007684ff9bbdb839de76882d1"
    private const val NEW_CALLBACK = "run_3f2f38f16c574a29b89294fcf70a5740"

    fun verify(activity: Activity, instrumentation: Instrumentation, output: File): JSONObject {
        try {
            return verifyOwned(activity, instrumentation, output)
        } catch (error: Throwable) {
            val diagnostic = File(output, "conversation-preservation-diagnostic.json")
            if (!diagnostic.exists()) {
                val code = (error as? Failure)?.code?.takeIf {
                    Regex("conversation_preservation\\.[a-z0-9_]{1,100}").matches(it)
                } ?: "conversation_preservation.native_helper_failed"
                diagnostic.writeText(JSONObject().put("passed", false).put("error_code", code)
                    .put("original_batch_passed", false).put("lost_baseline_restored", false).toString(), Charsets.UTF_8)
            }
            throw error
        }
    }

    private fun verifyOwned(activity: Activity, instrumentation: Instrumentation, output: File): JSONObject {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>()
            val error = AtomicReference<Throwable?>()
            instrumentation.runOnMainSync {
                try { result.set(action()) } catch (failure: Throwable) { error.set(failure) }
            }
            error.get()?.let { throw it }
            return result.get()
        }
        val root = File(output, "conversation-preservation-${UUID.randomUUID()}")
        requireSafe(root.mkdirs(), "fixture_output_unavailable")
        for (name in listOf("conversation_preservation_probe.py", "registered_install_probe.py",
                "business_chains_probe.py", "live_channel_smoke.py")) {
            instrumentation.context.assets.open(name).use { input ->
                File(root, name).outputStream().use { input.copyTo(it) }
            }
        }
        requireSafe(Python.isStarted(), "original_python_not_started")
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path",
            File(root, "conversation_preservation_probe.py").absolutePath)
        fun probe(function: String, vararg args: Any): JSONObject {
            val value = JSONObject(namespace.callAttr("get", function).callAttr("__call__", *args).toString())
            if (!value.optBoolean("ok")) {
                val code = value.optString("error_code").takeIf {
                    Regex("conversation_preservation\\.[a-z0-9_]{1,100}").matches(it)
                } ?: "conversation_preservation.original_read_failed"
                val stage = value.optString("error_stage").takeIf { Regex("[a-z_]{1,64}").matches(it) } ?: "unspecified"
                File(output, "conversation-preservation-diagnostic.json").writeText(JSONObject()
                    .put("passed", false).put("error_code", code).put("error_stage", stage).put("probe_function", function)
                    .put("original_batch_passed", false).put("lost_baseline_restored", false).toString(), Charsets.UTF_8)
            }
            requireSafe(value.optBoolean("ok"), value.optString("error_code", "original_read_failed"))
            return value
        }
        val before = main { registeredSnapshot(activity) }
        val history = probe("probe_json", before.payload.toString())
        val after = main { registeredSnapshot(activity) }
        requireSafe(before.payload.toString() == after.payload.toString() && before.changes == after.changes,
            "registered_ui_changed_during_read")

        val isolated = object : ContextWrapper(instrumentation.targetContext) {
            override fun getFilesDir(): File = File(root, "isolated-conversations").apply { mkdirs() }
        }
        val store = ConversationStore(isolated)
        try {
            val old = store.selected().sessionId
            store.rename(old, "TEST_ONLY retained first label")
            val other = store.create("TEST_ONLY retained second label").sessionId
            val user = ChatMessage(MessageRole.USER, "TEST_ONLY original user body\nwith trailing spaces  ")
            val hub = ChatMessage(MessageRole.HUB, "TEST_ONLY original hub body", previewTruncated = true,
                sourceRunId = "TEST_ONLY_prior_hub_run", sourceInboundEventId = "TEST_ONLY_prior_event")
            store.append(old, listOf(user, hub))
            store.append(other, listOf(ChatMessage(MessageRole.USER, "TEST_ONLY other user body"),
                ChatMessage(MessageRole.HUB, "TEST_ONLY other hub body")))
            store.saveViewport(old, "  TEST_ONLY first draft\nunchanged  ", 17, false)
            store.saveViewport(other, "TEST_ONLY second draft", 29, true)
            store.setWorkModeOverride(other, "2")
            val baseline = snapshot(store)
            val sessions = JSONArray().put(old).put(other).toString()
            val databasePath = File(isolated.filesDir, "ui/conversations.sqlite3").absolutePath
            fun digest() = probe("fixture_digest_json", databasePath, sessions).getString("digest")
            val oldDigest = digest()
            val run = "TEST_ONLY_preserved_budget_run"
            val event = "TEST_ONLY_preserved_budget_event"
            val item = JSONObject().put("kind", "status").put("phase", "budget").put("status", "notice")
                .put("text", "TEST_ONLY original budget progress projection")
            val progress = ChatMessage(MessageRole.SYSTEM, item.getString("text"),
                progress = ChatProgress.from(item), sourceRunId = run)
            store.acceptActivityPage(run, old, 7L, listOf(event to progress))
            val appended = snapshot(store)
            requireSafe(appended.conversations == baseline.conversations,
                "fixture_old_conversation_fields_changed")
            requireSafe(appended.messages.size == baseline.messages.size + 1 &&
                appended.messages.take(baseline.messages.size) == baseline.messages,
                "fixture_old_message_fields_changed")
            requireSafe(appended.deliveries.size == baseline.deliveries.size + 1 &&
                appended.deliveries.take(baseline.deliveries.size) == baseline.deliveries,
                "fixture_old_receipt_fields_changed")
            requireSafe(appended.meta.filterKeys { it !in setOf("activity:$run", "activity-session:$run") } == baseline.meta &&
                appended.meta["activity:$run"] == "7" && appended.meta["activity-session:$run"] == old,
                "fixture_unrelated_metadata_changed")
            requireSafe(store.projection(old).messages == listOf(user, hub, progress) &&
                receipt(store, "trace:$event") == old, "fixture_extra_row_not_exact_original_progress")
            val appendedDigest = digest()
            requireSafe(appendedDigest != oldDigest, "strict_digest_did_not_notice_legal_append")
            store.acceptActivityPage(run, old, 7L, listOf(event to progress))
            requireSafe(snapshot(store) == appended && digest() == appendedDigest,
                "fixture_activity_replay_duplicated_data")
        } finally {
            store.close()
        }
        return history.put("registered_ui_read_only", true).put("isolated_original_conversation_store", true)
            .put("all_old_columns_compared", true).put("old_bodies_drafts_labels_preserved", true)
            .put("new_row_only_budget_progress", true).put("new_receipt_exact_trace_target", true)
            .put("activity_page_replay_logically_idempotent", true).put("strict_digest_changed_by_legal_append", true)
            .put("lost_baseline_restored", false).put("original_batch_passed", false).put("passed", true)
    }

    private data class RegisteredSnapshot(val payload: JSONObject, val changes: Long)

    private fun registeredSnapshot(activity: Activity): RegisteredSnapshot {
        val owner = activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        val identity = owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }
            .invoke(owner) as JSONObject
        requireSafe(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"),
            "original_ui_identity_unavailable")
        val store = owner.javaClass.getDeclaredField("conversationStore").apply { isAccessible = true }.get(owner) as ConversationStore
        synchronized(store) {
            val db = database(store)
            requireSafe(db.isOpen && File(db.path).canonicalFile ==
                File(identity.getString("identity_directory"), "ui/conversations.sqlite3").canonicalFile,
                "original_ui_database_scope_mismatch")
            val changes = changes(db)
            val message = query(db, "SELECT rowid AS row_id,* FROM ui_messages WHERE rowid=3426").singleOrNull()
                ?: throw Failure("conversation_preservation.original_progress_row_missing")
            val firstUser = query(db, "SELECT rowid AS row_id,session_id,role FROM ui_messages " +
                "WHERE session_id=? AND role='USER' ORDER BY rowid LIMIT 1", arrayOf(NEW_SESSION)).singleOrNull()
                ?: throw Failure("conversation_preservation.new_user_row_missing")
            val oldAppends = JSONArray()
            query(db, "SELECT rowid AS row_id FROM ui_messages WHERE rowid>3425 AND session_id<>? ORDER BY rowid",
                arrayOf(NEW_SESSION)).forEach { oldAppends.put(JSONObject(it).getLong("row_id")) }
            val wrongTargets = JSONArray()
            query(db, "SELECT rowid AS row_id FROM ui_messages WHERE source_run_id IN (?,?) AND session_id<>? ORDER BY rowid",
                arrayOf(NEW_OWNER, NEW_CALLBACK, NEW_SESSION)).forEach { wrongTargets.put(JSONObject(it).getLong("row_id")) }
            val receipts = JSONObject()
            val traceReceipts = query(db, "SELECT response_id,session_id FROM ui_deliveries WHERE session_id=? " +
                "AND response_id LIKE 'trace:%' ORDER BY response_id LIMIT 4097", arrayOf(OLD_SESSION))
            requireSafe(traceReceipts.size <= 4096, "trace_receipt_inventory_too_large")
            traceReceipts.forEach { raw ->
                val value = JSONObject(raw)
                receipts.put(value.getString("response_id"), value.getString("session_id"))
            }
            fun meta(key: String): String? = db.rawQuery("SELECT value FROM ui_meta WHERE key=?", arrayOf(key))
                .use { if (it.moveToFirst()) it.getString(0) else null }
            val value = JSONObject().put("source", "original_ConversationStore").put("database_path", db.path)
                .put("message", JSONObject(message)).put("first_new_user", JSONObject(firstUser))
                .put("old_append_row_ids", oldAppends).put("new_runs_in_old_sessions", wrongTargets)
                .put("trace_receipts", receipts).put("activity_cursor", meta("activity:$SOURCE_RUN") ?: JSONObject.NULL)
                .put("activity_session", meta("activity-session:$SOURCE_RUN") ?: JSONObject.NULL)
            requireSafe(changes(db) == changes, "registered_read_performed_sql_write")
            return RegisteredSnapshot(value, changes)
        }
    }

    private data class Snapshot(val conversations: List<String>, val messages: List<String>,
        val deliveries: List<String>, val meta: Map<String, String>)

    private fun snapshot(store: ConversationStore): Snapshot = synchronized(store) {
        val db = database(store)
        val meta = query(db, "SELECT * FROM ui_meta ORDER BY key").associate { raw ->
            val value = JSONObject(raw)
            value.getString("key") to value.getString("value")
        }
        Snapshot(query(db, "SELECT rowid AS row_id,* FROM ui_conversations ORDER BY rowid"),
            query(db, "SELECT rowid AS row_id,* FROM ui_messages ORDER BY rowid"),
            query(db, "SELECT rowid AS row_id,* FROM ui_deliveries ORDER BY rowid"), meta)
    }

    private fun receipt(store: ConversationStore, response: String): String? = synchronized(store) {
        database(store).rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(response))
            .use { if (it.moveToFirst()) it.getString(0) else null }
    }

    private fun database(store: ConversationStore): SQLiteDatabase = ConversationStore::class.java
        .getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store) as SQLiteDatabase

    private fun changes(db: SQLiteDatabase): Long = db.rawQuery("SELECT total_changes()", null)
        .use { check(it.moveToFirst()); it.getLong(0) }

    private fun query(db: SQLiteDatabase, sql: String, args: Array<String>? = null): List<String> =
        db.rawQuery(sql, args).use { cursor -> buildList {
            while (cursor.moveToNext()) {
                val value = JSONObject()
                for (index in 0 until cursor.columnCount) value.put(cursor.getColumnName(index), when (cursor.getType(index)) {
                    Cursor.FIELD_TYPE_NULL -> JSONObject.NULL
                    Cursor.FIELD_TYPE_INTEGER -> cursor.getLong(index)
                    Cursor.FIELD_TYPE_FLOAT -> cursor.getDouble(index)
                    Cursor.FIELD_TYPE_STRING -> cursor.getString(index)
                    else -> throw Failure("conversation_preservation.ui_column_type_invalid")
                })
                add(value.toString())
            }
        } }

    private fun requireSafe(value: Boolean, code: String) {
        if (!value) throw Failure(if (code.startsWith("conversation_preservation.")) code else "conversation_preservation.$code")
    }
}
