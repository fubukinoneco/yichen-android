package com.yichen.android

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.os.Looper
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Modifier
import java.math.BigInteger

/** Test-APK-only isolation: the real owner and SQLite store receive a private files directory. */
internal class UiConversationSandbox(base: Context, evidence: File) {
    val root = File(evidence, "isolated-app").canonicalFile
    val files = File(root, "files")
    private val cache = File(root, "cache")
    private val isolatedContext = object : ContextWrapper(base) {
        override fun getApplicationContext(): Context = this
        override fun getFilesDir(): File = files
        override fun getCacheDir(): File = cache
        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences =
            error("The UI sandbox forbids delegation to user SharedPreferences")
    }
    private val ownerClass = Class.forName("com.yichen.android.HubOwner")
    private val singleton = ownerClass.getDeclaredField("instance").apply {
        check(Modifier.isStatic(modifiers)) { "HubOwner.instance is not a process singleton" }
        isAccessible = true
    }
    private var originalOwner: Any? = null
    private var testOwner: Any? = null
    private var installed = false

    init {
        check(root.parentFile == evidence.canonicalFile && root.mkdirs()) { "Cannot create isolated UI files" }
        check(files.mkdirs() && cache.mkdirs()) { "Cannot create isolated UI storage directories" }
        File(files, "beichen").apply { check(mkdirs()) }
            .resolve("ui-test-business-marker.bin").writeBytes(
                "UI TEST ONLY: navigation and hiding must leave backend storage untouched.".toByteArray(Charsets.UTF_8))
    }

    fun install() {
        requireMainThread()
        check(!installed) { "UI owner isolation is already installed" }
        originalOwner = singleton.get(null)
        val owner = newOwner()
        singleton.set(null, owner)
        testOwner = owner
        installed = true
        assertModelFree()
    }

    fun reopenOwner() {
        requireMainThread()
        check(installed) { "UI owner isolation was not installed" }
        assertModelFree()
        closeTestStore()
        val owner = newOwner()
        singleton.set(null, owner)
        testOwner = owner
        assertModelFree()
    }

    fun restore() {
        requireMainThread()
        if (!installed) return
        try {
            closeTestStore()
        } finally {
            singleton.set(null, originalOwner)
            testOwner = null
            installed = false
        }
    }

    fun assertModelFree() {
        check(singleton.get(null) === testOwner) { "The display or navigation flow replaced its isolated owner" }
        check(!Python.isStarted()) { "Conversation UI started Python" }
        check(readOwnerField("ready") == false) { "The synthetic UI owner became connected" }
        check(readOwnerField("bridge") == null && readOwnerField("worker") == null) {
            "Conversation UI created a runtime bridge or worker"
        }
    }

    fun activeRunId(): String? = readOwnerField("activeRunId") as? String

    fun displayPercent(): Int = readStore().metadata["display_percent"]?.toInt() ?: 100

    fun injectPoll(result: JSONObject) {
        requireMainThread()
        assertModelFree()
        invokeOwner("applyPoll", arrayOf<Class<*>>(JSONObject::class.java), arrayOf<Any>(result))
        invokeOwner("publish", emptyArray(), emptyArray())
        assertModelFree()
    }

    fun acceptDraft(sessionId: String, submitted: String) {
        requireMainThread()
        assertModelFree()
        invokeOwner("acceptSubmittedDraft", arrayOf<Class<*>>(String::class.java, String::class.java),
            arrayOf<Any>(sessionId, submitted))
        invokeOwner("publish", emptyArray(), emptyArray())
        assertModelFree()
    }

    // Each observation opens SQLite independently; it does not query an owner's cached projection.
    fun readStore(): UiConversationSnapshot {
        val file = File(files, "ui/conversations.sqlite3").canonicalFile
        check(file.isFile && file.toPath().startsWith(root.toPath())) { "Missing isolated conversation SQLite file" }
        return SQLiteDatabase.openDatabase(file.absolutePath, null, SQLiteDatabase.OPEN_READONLY).use { db ->
            val meta = linkedMapOf<String, String>()
            db.query("ui_meta", arrayOf("key", "value"), null, null, null, null, "key ASC").use { cursor ->
                while (cursor.moveToNext()) meta[cursor.getString(0)] = cursor.getString(1)
            }
            val rows = linkedMapOf<String, UiConversationRow>()
            db.query("ui_conversations", arrayOf("session_id", "sequence", "label", "hidden", "draft",
                "scroll_y", "follow_bottom", "message_offset", "created_at"), null, null, null, null, "session_id ASC").use { cursor ->
                while (cursor.moveToNext()) {
                    val row = UiConversationRow(cursor.getString(0), BigInteger(cursor.getString(1)),
                        cursor.getString(2), cursor.getInt(3) != 0, cursor.getString(4), cursor.getInt(5),
                        cursor.getInt(6) != 0, cursor.getLong(7), cursor.getLong(8))
                    rows[row.id] = row
                }
            }
            val messages = linkedMapOf<String, MutableList<UiConversationMessage>>()
            db.query("ui_messages", arrayOf("session_id", "position", "role", "text", "is_error", "truncated"),
                null, null, null, null, "session_id ASC, position ASC").use { cursor ->
                while (cursor.moveToNext()) messages.getOrPut(cursor.getString(0)) { mutableListOf() }.add(
                    UiConversationMessage(cursor.getLong(1), cursor.getString(2), cursor.getString(3),
                        cursor.getInt(4) != 0, cursor.getInt(5) != 0))
            }
            val deliveries = linkedMapOf<String, String>()
            db.query("ui_deliveries", arrayOf("response_id", "session_id"), null, null, null, null,
                "response_id ASC").use { cursor ->
                while (cursor.moveToNext()) deliveries[cursor.getString(0)] = cursor.getString(1)
            }
            val selected = requireNotNull(meta["selected_session"]) { "SQLite did not persist the selected session" }
            check(selected in rows) { "Selected SQLite conversation has no row" }
            UiConversationSnapshot(selected, BigInteger(requireNotNull(meta["next_sequence"])), meta, rows,
                messages.mapValues { it.value.toList() }, deliveries)
        }
    }

    private fun newOwner(): Any {
        val constructor = ownerClass.getDeclaredConstructor(Context::class.java).apply { isAccessible = true }
        return unwrapReflection { constructor.newInstance(isolatedContext) }
    }

    private fun readOwnerField(name: String): Any? = ownerClass.getDeclaredField(name).apply { isAccessible = true }
        .get(testOwner ?: error("There is no isolated owner"))

    private fun invokeOwner(name: String, types: Array<Class<*>>, arguments: Array<Any>) {
        val method = ownerClass.getDeclaredMethod(name, *types).apply { isAccessible = true }
        unwrapReflection { method.invoke(testOwner ?: error("There is no isolated owner"), *arguments) }
    }

    private fun closeTestStore() {
        val owner = testOwner ?: return
        val store = ownerClass.getDeclaredField("conversationStore").apply { isAccessible = true }.get(owner)
        val helper = store.javaClass.getDeclaredField("helper").apply { isAccessible = true }.get(store)
        (helper as SQLiteOpenHelper).close()
    }

    private fun <T> unwrapReflection(block: () -> T): T = try {
        block()
    } catch (error: InvocationTargetException) {
        throw error.targetException
    }

    private fun requireMainThread() {
        check(Looper.myLooper() == Looper.getMainLooper()) { "Owner injection must run on the main thread" }
    }
}

internal data class UiConversationRow(
    val id: String,
    val sequence: BigInteger,
    val label: String,
    val hidden: Boolean,
    val draft: String,
    val scrollY: Int,
    val followBottom: Boolean,
    val messageOffset: Long,
    val createdAt: Long,
)

internal data class UiConversationMessage(
    val position: Long,
    val role: String,
    val text: String,
    val error: Boolean,
    val truncated: Boolean,
)

internal data class UiConversationSnapshot(
    val selected: String,
    val nextSequence: BigInteger,
    val metadata: Map<String, String>,
    val rows: Map<String, UiConversationRow>,
    val messages: Map<String, List<UiConversationMessage>>,
    val deliveries: Map<String, String>,
) {
    val visible: List<UiConversationRow> get() = rows.values.filterNot { it.hidden }
    fun row(id: String): UiConversationRow = rows[id] ?: error("Missing persisted conversation: $id")
    fun text(id: String): List<String> = messages[id].orEmpty().map { it.text }

    fun toJson(): JSONObject = JSONObject()
        .put("selected_session", selected).put("next_sequence", nextSequence.toString())
        .put("metadata", JSONObject(metadata as Map<*, *>))
        .put("conversations", JSONArray(rows.values.map { row -> JSONObject()
            .put("session_id", row.id).put("sequence", row.sequence.toString()).put("label", row.label)
            .put("hidden", row.hidden).put("draft", row.draft).put("scroll_y", row.scrollY)
            .put("follow_bottom", row.followBottom).put("message_offset", row.messageOffset)
            .put("created_at", row.createdAt) }))
        .put("messages", JSONObject().apply { messages.forEach { (id, values) -> put(id, JSONArray(values.map {
            JSONObject().put("position", it.position).put("role", it.role).put("text", it.text)
                .put("error", it.error).put("truncated", it.truncated)
        })) } })
        .put("deliveries", JSONObject(deliveries as Map<*, *>))
}
