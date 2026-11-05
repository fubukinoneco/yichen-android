package com.yichen.android

import android.content.Context
import android.content.ContextWrapper
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteConstraintException
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Test APK only: presentation persistence and DTO guards, not a microphone/model gate. */
internal object SpeechInputProjectionProbe {
    fun run(context: Context, evidence: File): JSONObject {
        val ticket = "d".repeat(32)
        val valid = JSONObject().put("text", "  captured transcript  ").put("input_kind", "microphone")
            .put("submitted", false).put("capture_ticket", ticket)
        check(microphoneTranscript(valid, ticket) == "captured transcript")
        val bad = listOf(
            "input_kind" to "file", "input_kind" to JSONObject.NULL,
            "capture_ticket" to "e".repeat(32), "submitted" to true, "submitted" to "false",
            "text" to " ", "text" to "a".repeat(32_769), "text" to 1,
            "_host_error" to JSONObject().put("code", "speech.failed"),
        )
        bad.forEach { (key, value) ->
            check(runCatching { microphoneTranscript(JSONObject(valid.toString()).put(key, value), ticket) }.isFailure)
        }
        val idle = MicrophoneInputTarget("session", "authentication", null, null)
        check(idle.matches("session", "authentication", null, null))
        check(!idle.matches("session", "authentication", "run", "input"))
        val pending = MicrophoneInputTarget("session", "authentication", "run", "input")
        check(pending.matches("session", "authentication", "run", "input"))
        check(!pending.matches("other", "authentication", "run", "input"))
        check(!pending.matches("session", "other", "run", "input"))
        check(!pending.matches("session", "authentication", "other", "input"))
        check(!pending.matches("session", "authentication", "run", "other"))
        check(runCatching { ChatMessage(MessageRole.HUB, "not user", inputModality = VOICE_INPUT_MODALITY) }.isFailure)
        val versions = JSONArray()
        for (version in 1..3) {
            verifyMigration(context, evidence, version)
            versions.put(version)
        }
        return JSONObject().put("passed", true).put("scope", "isolated_voice_source_projection")
            .put("legacy_schema_versions", versions).put("dto_rejections", bad.size)
            .put("physical_microphone_tested", false).put("native_model_tested", false)
            .put("paid_calls", 0).put("user_data_mutated", false)
    }

    private fun verifyMigration(context: Context, evidence: File, version: Int) {
        val directory = File(evidence, "voice-input-schema-$version").canonicalFile
        check(directory.parentFile == evidence.canonicalFile && directory.mkdirs())
        val isolated = object : ContextWrapper(context) {
            override fun getFilesDir(): File = directory
            override fun getApplicationContext(): Context = this
        }
        val ui = File(directory, "ui").apply { check(mkdirs()) }
        val file = File(ui, "conversations.sqlite3")
        val session = "android-local-1"
        SQLiteDatabase.openOrCreateDatabase(file, null).use { db ->
            db.execSQL("CREATE TABLE ui_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.execSQL("CREATE TABLE ui_conversations (session_id TEXT PRIMARY KEY,sequence TEXT NOT NULL," +
                "label TEXT NOT NULL,hidden INTEGER NOT NULL DEFAULT 0,draft TEXT NOT NULL DEFAULT ''," +
                "scroll_y INTEGER NOT NULL DEFAULT 0,follow_bottom INTEGER NOT NULL DEFAULT 1," +
                "message_offset INTEGER NOT NULL DEFAULT 0,created_at INTEGER NOT NULL)")
            val progress = if (version >= 2) ",progress_phase TEXT,progress_status TEXT,tool_name TEXT,tool_call_id TEXT" else ""
            val audio = if (version >= 3) ",audio_path TEXT" else ""
            db.execSQL("CREATE TABLE ui_messages (session_id TEXT NOT NULL REFERENCES ui_conversations(session_id)," +
                "position INTEGER NOT NULL,role TEXT NOT NULL,text TEXT NOT NULL,is_error INTEGER NOT NULL," +
                "truncated INTEGER NOT NULL$progress$audio,PRIMARY KEY(session_id,position))")
            db.execSQL("CREATE TABLE ui_deliveries (response_id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES ui_conversations(session_id))")
            for ((key, value) in listOf("next_sequence" to "2", "selected_session" to session, "activity:existing-run" to "17"))
                db.execSQL("INSERT INTO ui_meta VALUES (?,?)", arrayOf(key, value))
            db.execSQL("INSERT INTO ui_conversations VALUES (?,?,'existing',0,'draft',31,0,0,123)", arrayOf(session, "1"))
            for ((index, role) in listOf("USER", "HUB").withIndex())
                db.execSQL("INSERT INTO ui_messages (session_id,position,role,text,is_error,truncated) VALUES (?,?,?, ?,0,0)",
                    arrayOf(session, index + 1, role, "legacy-$index"))
            db.version = version
        }
        ConversationStore(isolated).let { store ->
            try {
                val before = store.projection(session)
                check(before.messages.map { it.text } == listOf("legacy-0", "legacy-1"))
                check(before.messages.all { it.inputModality == null })
                check(before.draft == "draft" && before.scrollY == 31 && !before.followBottom)
                check(store.selected().sessionId == session && store.activityCursors()["existing-run"] == 17L)
                store.append(session, listOf(ChatMessage(MessageRole.USER, "captured", inputModality = VOICE_INPUT_MODALITY),
                    ChatMessage(MessageRole.USER, "typed")))
                check(store.acceptDelivery("same-response", session, listOf(ChatMessage(MessageRole.HUB, "result"))))
                check(!store.acceptDelivery("same-response", session, listOf(ChatMessage(MessageRole.HUB, "duplicate"))))
                check(store.projection(session).messages.size == 5)
            } finally { store.close() }
        }
        ConversationStore(isolated).let { store ->
            try {
                val reopened = store.projection(session)
                check(reopened.messages[2].inputModality == VOICE_INPUT_MODALITY)
                check(reopened.messages[3].inputModality == null)
                check(reopened.messages.map { it.text } == listOf("legacy-0", "legacy-1", "captured", "typed", "result"))
                check(!store.acceptDelivery("same-response", session, listOf(ChatMessage(MessageRole.HUB, "duplicate"))))
                store.append(session, (0..200).map { ChatMessage(MessageRole.USER, "stress-$it",
                    inputModality = VOICE_INPUT_MODALITY.takeIf { _ -> it % 2 == 0 }) })
                val retained = store.projection(session)
                check(retained.messages.size == 200 && retained.messages.first().text == "stress-1")
                check(retained.messages.last().text == "stress-200" && retained.messageOffset == 6L)
                check(retained.messages.last().inputModality == VOICE_INPUT_MODALITY)
            } finally { store.close() }
        }
        SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READWRITE).use { db ->
            check(db.version == 4)
            val refused = runCatching {
                db.execSQL("INSERT INTO ui_messages (session_id,position,role,text,is_error,truncated,input_modality) " +
                    "VALUES (?,1000,'HUB','must not insert',0,0,'voice')", arrayOf(session))
            }.exceptionOrNull()
            check(refused is SQLiteConstraintException)
        }
    }
}
