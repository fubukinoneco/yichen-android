package com.yichen.android

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.io.File
import java.math.BigInteger

internal data class ConversationMetadata(val sessionId: String, val sequence: String, val label: String, val hidden: Boolean)
internal data class ConversationSearchPage(val items: List<ConversationMetadata>, val count: Long, val offset: Long)

internal data class ConversationProjection(
    val metadata: ConversationMetadata,
    val messages: List<ChatMessage>,
    val messageOffset: Long,
    val draft: String,
    val scrollY: Int,
    val followBottom: Boolean,
    val workModeOverride: String? = null,
    val hasMore: Boolean = false,
)

// Android presentation data only. Hiding a row never mutates the harness or Xingshi stores.
internal class ConversationStore(context: Context) {
    private val helper = Database(context)
    private val db get() = helper.writableDatabase

    init {
        transaction {
            if (meta("next_sequence") == null) {
                insertConversation(LEGACY_SESSION, "0", context.getString(R.string.ui_main_conversation), false)
                putMeta("next_sequence", "1")
                putMeta("selected_session", LEGACY_SESSION)
            }
            if (meta("selected_session")?.let { find(it) } == null) {
                val first = visible(1).firstOrNull() ?: allocate(context.getString(R.string.ui_new_conversation))
                putMeta("selected_session", first.sessionId)
            }
            if (meta("display_percent") == null) putMeta("display_percent", UiDisplayProfile.DEFAULT_PERCENT.toString())
        }
    }

    @Synchronized fun selected(): ConversationMetadata = find(requireNotNull(meta("selected_session")))
        ?: error("Selected conversation is unavailable")

    @Synchronized fun displayPercent(): Int = meta("display_percent")?.toIntOrNull()
        ?.takeIf { it in UiDisplayProfile.supported } ?: UiDisplayProfile.DEFAULT_PERCENT

    @Synchronized fun setDisplayPercent(percent: Int) = transaction {
        require(percent in UiDisplayProfile.supported)
        putMeta("display_percent", percent.toString())
    }

    @Synchronized fun workModeOverride(sessionId: String): String? {
        requireNotNull(find(sessionId))
        return meta("work-mode:$sessionId")?.takeUnless { it == "default" }
    }

    @Synchronized fun setWorkModeOverride(sessionId: String, modeId: String?) = transaction {
        requireNotNull(find(sessionId))
        require(modeId == null || modeId.matches(Regex("[1-9][0-9]*")))
        putMeta("work-mode:$sessionId", modeId ?: "default")
    }

    @Synchronized fun find(sessionId: String): ConversationMetadata? = db.query(
        "ui_conversations", arrayOf("session_id", "sequence", "label", "hidden"), "session_id=?",
        arrayOf(sessionId), null, null, null,
    ).use { cursor ->
        if (cursor.moveToFirst()) ConversationMetadata(cursor.getString(0), cursor.getString(1),
            cursor.getString(2), cursor.getInt(3) != 0) else null
    }

    @Synchronized fun visible(limit: Int = 100, offset: Long = 0L): List<ConversationMetadata> = db.query(
        "ui_conversations", arrayOf("session_id", "sequence", "label", "hidden"), "hidden=0", null,
        null, null, "length(sequence) DESC, sequence DESC", "${offset.coerceAtLeast(0)},${limit.coerceAtLeast(1)}",
    ).use { cursor ->
        buildList {
            while (cursor.moveToNext()) add(ConversationMetadata(cursor.getString(0), cursor.getString(1),
                cursor.getString(2), false))
        }
    }

    @Synchronized fun visibleCount(): Long = db.rawQuery("SELECT count(*) FROM ui_conversations WHERE hidden=0", null)
        .use { it.moveToFirst(); it.getLong(0) }

    @Synchronized fun searchVisible(query: String, limit: Int = 100, offset: Long = 0L): ConversationSearchPage = transaction {
        require(query.isNotBlank() && query.length <= MAX_SEARCH_CHARS && limit in 1..100 && offset >= 0)
        // instr treats %, _, quotes and regex syntax as literal, case-sensitive text.
        val predicate = "c.hidden=0 AND (instr(c.label,?)>0 OR EXISTS " +
            "(SELECT 1 FROM ui_messages m WHERE m.session_id=c.session_id AND m.progress_phase IS NULL " +
            "AND m.position IN (SELECT position FROM ui_messages WHERE session_id=c.session_id ORDER BY position DESC LIMIT 200) AND instr(m.text,?)>0))"
        val count = db.rawQuery("SELECT count(*) FROM ui_conversations c WHERE $predicate", arrayOf(query, query))
            .use { it.moveToFirst(); it.getLong(0) }
        val lastOffset = ((count - 1).coerceAtLeast(0) / limit) * limit
        val pageOffset = ((offset / limit) * limit).coerceAtMost(lastOffset)
        val items = db.rawQuery("SELECT c.session_id,c.sequence,c.label,c.hidden FROM ui_conversations c " +
            "WHERE $predicate ORDER BY length(c.sequence) DESC,c.sequence DESC LIMIT ? OFFSET ?",
            arrayOf(query, query, limit.toString(), pageOffset.toString())).use { cursor ->
            buildList {
                while (cursor.moveToNext()) add(ConversationMetadata(cursor.getString(0), cursor.getString(1),
                    cursor.getString(2), cursor.getInt(3) != 0))
            }
        }
        ConversationSearchPage(items, count, pageOffset)
    }

    @Synchronized fun close() = helper.close()

    @Synchronized fun create(label: String, draft: String = ""): ConversationMetadata = transaction {
        require(draft.length <= MAX_DRAFT_CHARS)
        allocate(normalizeLabel(label)).also {
            if (draft.isNotEmpty()) saveViewport(it.sessionId, draft, 0, true)
            putMeta("selected_session", it.sessionId)
        }
    }

    @Synchronized fun select(sessionId: String): ConversationMetadata = transaction {
        requireNotNull(find(sessionId)).also { putMeta("selected_session", sessionId) }
    }

    @Synchronized fun rename(sessionId: String, label: String) {
        val value = normalizeLabel(label)
        require(db.update("ui_conversations", ContentValues().apply { put("label", value) },
            "session_id=?", arrayOf(sessionId)) == 1)
    }

    @Synchronized fun hide(sessionId: String, defaultLabel: String): ConversationMetadata = transaction {
        require(db.update("ui_conversations", ContentValues().apply { put("hidden", 1) },
            "session_id=?", arrayOf(sessionId)) == 1)
        val selectedId = requireNotNull(meta("selected_session"))
        val first = visible(1).firstOrNull()
        when {
            first == null -> allocate(normalizeLabel(defaultLabel)).also { putMeta("selected_session", it.sessionId) }
            selectedId == sessionId -> first.also { putMeta("selected_session", it.sessionId) }
            else -> requireNotNull(find(selectedId))
        }
    }

    // Recovered backend tasks can belong to hidden or pre-migration sessions. Do not expose them in the list.
    @Synchronized fun retainBackendSession(sessionId: String, label: String): ConversationMetadata = transaction {
        require(sessionId.isNotBlank() && sessionId.length <= MAX_SESSION_LENGTH)
        val recoveredNumber = Regex("android-local-([1-9][0-9]*)").matchEntire(sessionId)?.groupValues?.get(1)
        if (recoveredNumber != null) {
            val next = BigInteger(requireNotNull(meta("next_sequence")))
            val afterRecovered = BigInteger(recoveredNumber).add(BigInteger.ONE)
            if (next < afterRecovered) putMeta("next_sequence", afterRecovered.toString())
        }
        find(sessionId) ?: run {
            insertConversation(sessionId, recoveredNumber ?: "0", normalizeLabel(label), true)
            requireNotNull(find(sessionId))
        }
    }

    @Synchronized fun messageCount(sessionId: String): Long = db.rawQuery(
        "SELECT count(*) FROM ui_messages WHERE session_id=?", arrayOf(sessionId)).use {
        check(it.moveToFirst()); it.getLong(0)
    }

    @Synchronized fun projection(sessionId: String, limit: Int = MAX_MESSAGES): ConversationProjection {
        val metadata = requireNotNull(find(sessionId))
        val view = db.query("ui_conversations", arrayOf("draft", "scroll_y", "follow_bottom", "message_offset"),
            "session_id=?", arrayOf(sessionId), null, null, null).use { cursor ->
            check(cursor.moveToFirst())
            arrayOf(cursor.getString(0), cursor.getInt(1), cursor.getInt(2), cursor.getLong(3))
        }
        val messages = db.query("ui_messages", arrayOf("role", "text", "is_error", "truncated", "progress_phase", "progress_status", "tool_name", "tool_call_id", "audio_path", "input_modality", "source_run_id", "source_inbound_event_id", "attachment_projection", "final_response_id"),
            "session_id=?", arrayOf(sessionId), null, null, "position DESC", limit.toString()).use { cursor ->
            buildList {
                while (cursor.moveToNext()) {
                    val storedAttachment = cursor.getString(12)
                    val role = MessageRole.valueOf(cursor.getString(0))
                    val sticker = if (role == MessageRole.USER) FrameworkStickerProjection.fromStored(storedAttachment) else null
                    val userAttachment = if (role == MessageRole.USER) UserAttachmentProjection.fromStored(storedAttachment) else null
                    add(ChatMessage(role,
                    cursor.getString(1), cursor.getInt(2) != 0, cursor.getInt(3) != 0,
                    if (cursor.isNull(4)) null else ChatProgress(cursor.getString(4), cursor.getString(5),
                        cursor.getString(6), cursor.getString(7)), cursor.getString(8), cursor.getString(9),
                    cursor.getString(10), cursor.getString(11),
                    attachment = if (sticker == null && userAttachment == null) ResponseAttachmentProjection.fromStored(storedAttachment) else null,
                    sticker = sticker, userAttachment = userAttachment, finalResponseId = cursor.getString(13)))
                }
            }
        }
        val count = messageCount(sessionId)
        return ConversationProjection(metadata, messages.reversed(), (view[3] as Long) + (count - messages.size), view[0] as String,
            view[1] as Int, view[2] as Int != 0, workModeOverride(sessionId), count > messages.size)
    }

    @Synchronized fun saveViewport(sessionId: String, draft: String, scrollY: Int, followBottom: Boolean) {
        require(draft.length <= MAX_DRAFT_CHARS)
        require(db.update("ui_conversations", ContentValues().apply {
            put("draft", draft); put("scroll_y", scrollY.coerceAtLeast(0)); put("follow_bottom", if (followBottom) 1 else 0)
        }, "session_id=?", arrayOf(sessionId)) == 1)
    }

    @Synchronized fun clearSubmittedDraft(sessionId: String, submitted: String): Unit = transaction {
        val draft = db.rawQuery("SELECT draft FROM ui_conversations WHERE session_id=?", arrayOf(sessionId)).use {
            require(it.moveToFirst()); it.getString(0)
        }
        if (draft == submitted) db.update("ui_conversations", ContentValues().apply { put("draft", "") },
            "session_id=? AND draft=?", arrayOf(sessionId, draft))
    }

    @Synchronized fun append(sessionId: String, messages: List<ChatMessage>) = transaction {
        appendInTransaction(sessionId, messages)
    }

    // Local presentation acceptance is not backend Run admission or memory ingestion.
    @Synchronized fun acceptSubmissionPreview(sessionId: String, submitted: String,
        messages: List<ChatMessage>): Unit = transaction {
        appendInTransaction(sessionId, messages)
        clearSubmittedDraft(sessionId, submitted)
    }

    @Synchronized fun restoreEmptySubmissionDraft(sessionId: String, submitted: String) {
        require(submitted.length <= MAX_DRAFT_CHARS)
        db.update("ui_conversations", ContentValues().apply { put("draft", submitted) },
            "session_id=? AND draft=''", arrayOf(sessionId))
    }

    @Synchronized fun interactionWasPresented(interactionId: String, sessionId: String): Boolean =
        meta("interaction:$interactionId") == sessionId

    @Synchronized fun appendInteraction(sessionId: String, interactionId: String,
        messages: List<ChatMessage>): Boolean = transaction {
        require(interactionId.isNotBlank())
        if (interactionWasPresented(interactionId, sessionId)) false else {
            appendInTransaction(sessionId, messages)
            putMeta("interaction:$interactionId", sessionId)
            true
        }
    }

    // The presentation owner durably accepts the original-target delivery before releasing its lease.
    @Synchronized fun acceptDelivery(responseId: String, sessionId: String, messages: List<ChatMessage>,
        interactionIds: List<String> = emptyList()): Boolean = transaction {
        acceptDeliveryInTransaction(responseId, sessionId, messages, interactionIds)
    }

    @Synchronized fun acceptRoutedDelivery(responseId: String, sessionId: String,
        messages: List<ChatMessage>, interactionIds: List<String> = emptyList()): Boolean =
        acceptRoutedDeliveryOutcome(responseId, sessionId, messages, interactionIds).accepted

    data class DeliveryAcceptance(val accepted: Boolean, val inserted: Boolean)

    @Synchronized fun acceptRoutedDeliveryOutcome(responseId: String, sessionId: String,
        messages: List<ChatMessage>, interactionIds: List<String> = emptyList()): DeliveryAcceptance = transaction {
        if (find(sessionId)?.hidden != false) DeliveryAcceptance(false, false) else
            DeliveryAcceptance(true, acceptDeliveryInTransaction(responseId, sessionId, messages, interactionIds))
    }

    private fun acceptDeliveryInTransaction(responseId: String, sessionId: String,
        messages: List<ChatMessage>, interactionIds: List<String>): Boolean {
        require(responseId.isNotBlank())
        val priorSession = db.rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(responseId))
            .use { if (it.moveToFirst()) it.getString(0) else null }
        if (priorSession != null) {
            require(priorSession == sessionId) { "Delivery target changed" }
            return false
        } else {
            appendInTransaction(sessionId, messages)
            db.insertOrThrow("ui_deliveries", null, ContentValues().apply {
                put("response_id", responseId); put("session_id", sessionId)
            })
            interactionIds.filter { it.isNotBlank() }.forEach { putMeta("interaction:$it", sessionId) }
            return true
        }
    }

    @Synchronized fun acceptActivityPage(runId: String, sessionId: String, cursor: Long,
        events: List<Pair<String, ChatMessage>>): Unit = transaction {
        require(runId.isNotBlank() && runId.length <= 128 && cursor >= 0 && events.size <= 32)
        val key = "activity:$runId"
        val targetKey = "activity-session:$runId"
        require(meta(targetKey)?.let { it == sessionId } != false) { "Activity run target changed" }
        val prior = meta(key)?.toLong() ?: 0L
        require(cursor >= prior) { "Activity cursor regressed" }
        val fresh = mutableListOf<ChatMessage>()
        for ((eventId, message) in events) {
            require(eventId.isNotBlank() && eventId.length <= 128 && message.progress != null)
            val responseId = "trace:$eventId"
            val target = db.rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(responseId))
                .use { if (it.moveToFirst()) it.getString(0) else null }
            if (target == null) {
                fresh.add(message)
                db.insertOrThrow("ui_deliveries", null, ContentValues().apply {
                    put("response_id", responseId); put("session_id", sessionId)
                })
            } else require(target == sessionId) { "Activity target changed" }
        }
        appendInTransaction(sessionId, fresh)
        putMeta(key, cursor.toString())
        putMeta(targetKey, sessionId)
    }

    @Synchronized fun activityCursors(): Map<String, Long> = db.rawQuery(
        "SELECT key,value FROM ui_meta WHERE key GLOB 'activity:*' ORDER BY rowid DESC LIMIT 256", null,
    ).use { cursor -> buildMap {
        while (cursor.moveToNext()) put(cursor.getString(0).removePrefix("activity:"), cursor.getString(1).toLong())
    } }

    @Synchronized fun conversationDebugRunIds(sessionId: String): List<String> = db.rawQuery(
        "SELECT source_run_id FROM ui_messages WHERE session_id=? AND source_run_id IS NOT NULL " +
            "GROUP BY source_run_id ORDER BY max(position) DESC LIMIT 64", arrayOf(sessionId),
    ).use { cursor -> buildList { while (cursor.moveToNext()) add(cursor.getString(0)) } }

    private fun appendInTransaction(sessionId: String, messages: List<ChatMessage>) {
        requireNotNull(find(sessionId))
        var position = db.rawQuery("SELECT coalesce(max(position),0) FROM ui_messages WHERE session_id=?", arrayOf(sessionId))
            .use { it.moveToFirst(); it.getLong(0) }
        for (message in messages) {
            position = Math.addExact(position, 1L)
            db.insertOrThrow("ui_messages", null, ContentValues().apply {
                put("session_id", sessionId); put("position", position); put("role", message.role.name)
                put("text", message.text); put("is_error", if (message.isError) 1 else 0)
                put("truncated", if (message.previewTruncated) 1 else 0)
                put("progress_phase", message.progress?.phase); put("progress_status", message.progress?.status)
                put("tool_name", message.progress?.toolName); put("tool_call_id", message.progress?.toolCallId)
                put("audio_path", message.audioPath)
                put("input_modality", message.inputModality)
                put("source_run_id", message.sourceRunId)
                put("source_inbound_event_id", message.sourceInboundEventId)
                put("final_response_id", message.finalResponseId)
                put("attachment_projection", message.userAttachment?.toJson()?.toString()
                    ?: message.sticker?.toJson()?.toString() ?: message.attachment?.toJson()?.toString())
            })
        }
        // Retain history on disk; projection limits are display windows, not deletion rules.
    }

    @Synchronized fun ownsUserAttachment(sessionId: String, attachment: UserAttachmentProjection): Boolean = db.rawQuery(
        "SELECT 1 FROM ui_messages WHERE session_id=? AND role='USER' AND attachment_projection=? LIMIT 1",
        arrayOf(sessionId, attachment.toJson().toString())).use { it.moveToFirst() }

    @Synchronized fun ownsSticker(sessionId: String, sticker: FrameworkStickerProjection): Boolean = db.rawQuery(
        "SELECT 1 FROM ui_messages WHERE session_id=? AND role='USER' AND attachment_projection=? LIMIT 1",
        arrayOf(sessionId, sticker.toJson().toString())).use { it.moveToFirst() }

    private fun allocate(label: String): ConversationMetadata {
        val raw = requireNotNull(meta("next_sequence"))
        require(raw.matches(Regex("[1-9][0-9]*"))) { "Invalid conversation sequence" }
        val sequence = BigInteger(raw)
        val sessionId = "android-local-$sequence"
        require(sessionId.length <= MAX_SESSION_LENGTH) { "Conversation ID capacity reached" }
        insertConversation(sessionId, sequence.toString(), label, false)
        putMeta("next_sequence", sequence.add(BigInteger.ONE).toString())
        return ConversationMetadata(sessionId, sequence.toString(), label, false)
    }

    private fun insertConversation(sessionId: String, sequence: String, label: String, hidden: Boolean) {
        db.insertOrThrow("ui_conversations", null, ContentValues().apply {
            put("session_id", sessionId); put("sequence", sequence); put("label", label)
            put("hidden", if (hidden) 1 else 0); put("created_at", System.currentTimeMillis())
        })
    }

    private fun normalizeLabel(label: String): String = label.trim().also {
        require(it.isNotEmpty() && it.length <= MAX_LABEL_CHARS) { "Invalid conversation label" }
    }

    private fun meta(key: String): String? = db.rawQuery("SELECT value FROM ui_meta WHERE key=?", arrayOf(key)).use {
        if (it.moveToFirst()) it.getString(0) else null
    }

    private fun putMeta(key: String, value: String) {
        check(db.insertWithOnConflict("ui_meta", null, ContentValues().apply { put("key", key); put("value", value) },
            SQLiteDatabase.CONFLICT_REPLACE) != -1L)
    }

    private fun <T> transaction(block: () -> T): T {
        val database = db
        database.beginTransaction()
        try {
            return block().also { database.setTransactionSuccessful() }
        } finally {
            database.endTransaction()
        }
    }

    private class Database(context: Context) : SQLiteOpenHelper(context,
        File(File(context.filesDir, "ui").apply { mkdirs() }, "conversations.sqlite3").absolutePath, null, 7) {
        override fun onConfigure(db: SQLiteDatabase) { db.setForeignKeyConstraintsEnabled(true) }
        override fun onCreate(db: SQLiteDatabase) {
            db.execSQL("CREATE TABLE ui_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execSQL("CREATE TABLE ui_conversations (session_id TEXT PRIMARY KEY, sequence TEXT NOT NULL, " +
                "label TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)), " +
                "draft TEXT NOT NULL DEFAULT '', scroll_y INTEGER NOT NULL DEFAULT 0, follow_bottom INTEGER NOT NULL DEFAULT 1, " +
                "message_offset INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)")
            db.execSQL("CREATE TABLE ui_messages (session_id TEXT NOT NULL REFERENCES ui_conversations(session_id), " +
                "position INTEGER NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, is_error INTEGER NOT NULL, " +
                "truncated INTEGER NOT NULL, progress_phase TEXT, progress_status TEXT, tool_name TEXT, tool_call_id TEXT, " +
                "audio_path TEXT, input_modality TEXT CHECK(input_modality IS NULL OR (input_modality='voice' AND role='USER')), " +
                "source_run_id TEXT, source_inbound_event_id TEXT, attachment_projection TEXT, final_response_id TEXT, PRIMARY KEY(session_id,position))")
            db.execSQL("CREATE TABLE ui_deliveries (response_id TEXT PRIMARY KEY, " +
                "session_id TEXT NOT NULL REFERENCES ui_conversations(session_id))")
        }
        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
            require(oldVersion in 1..6 && newVersion == 7) { "Unsupported presentation schema upgrade" }
            if (oldVersion == 1) for (column in listOf("progress_phase", "progress_status", "tool_name", "tool_call_id"))
                db.execSQL("ALTER TABLE ui_messages ADD COLUMN $column TEXT")
            if (oldVersion < 3) db.execSQL("ALTER TABLE ui_messages ADD COLUMN audio_path TEXT")
            if (oldVersion < 4) db.execSQL("ALTER TABLE ui_messages ADD COLUMN input_modality TEXT " +
                "CHECK(input_modality IS NULL OR (input_modality='voice' AND role='USER'))")
            if (oldVersion < 5) {
                db.execSQL("ALTER TABLE ui_messages ADD COLUMN source_run_id TEXT")
                db.execSQL("ALTER TABLE ui_messages ADD COLUMN source_inbound_event_id TEXT")
            }
            if (oldVersion < 6) db.execSQL("ALTER TABLE ui_messages ADD COLUMN attachment_projection TEXT")
            // Never infer a final-delivery binding from a legacy row's role or its neighbours.
            db.execSQL("ALTER TABLE ui_messages ADD COLUMN final_response_id TEXT")
        }
    }

    companion object {
        const val LEGACY_SESSION = "android-local-main"
        const val MAX_LABEL_CHARS = 80
        const val MAX_DRAFT_CHARS = 64 * 1024
        const val MAX_SEARCH_CHARS = 256
        private const val MAX_SESSION_LENGTH = 128
        private const val MAX_MESSAGES = 200
        private const val MAX_WINDOW_CHARS = 256 * 1024
    }
}
