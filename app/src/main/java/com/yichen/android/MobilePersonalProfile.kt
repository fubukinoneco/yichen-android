package com.yichen.android

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.AtomicFile
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.util.concurrent.Executors

internal data class PersonalProfileValues(val nickname: String = "", val birthday: String? = null,
    val introduction: String = "", val avatar: String? = null) {
    fun validate(today: LocalDate = LocalDate.now()): PersonalProfileValues {
        require(nickname.length <= 80 && nickname.none { it.isISOControl() })
        require(introduction.length <= 2000 && introduction.none { it == '\u0000' })
        require(birthday == null || birthday.matches(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")) &&
            LocalDate.parse(birthday).let { it.year in 1..9999 && !it.isAfter(today) })
        require(avatar == null || avatar.startsWith("data:image/png;base64,") && avatar.length <= 1_400_000)
        return this
    }
    fun toJson() = JSONObject().put("nickname", nickname).put("birthday", birthday ?: JSONObject.NULL)
        .put("introduction", introduction).put("avatar", avatar ?: JSONObject.NULL)
    companion object {
        fun fromJson(value: JSONObject): PersonalProfileValues {
            require(value.keys().asSequence().toSet() == setOf("nickname", "birthday", "introduction", "avatar"))
            require(value.opt("nickname") is String && value.opt("introduction") is String)
            require(value.isNull("birthday") || value.opt("birthday") is String)
            require(value.isNull("avatar") || value.opt("avatar") is String)
            return PersonalProfileValues(value.getString("nickname"),
                if (value.isNull("birthday")) null else value.getString("birthday"), value.getString("introduction"),
                if (value.isNull("avatar")) null else value.getString("avatar")).validate()
        }
    }
}

/** Editable personal content is separate from the signed identity document. */
internal class PersonalProfileStore(context: Context, workspace: File) {
    data class Snapshot(val revision: Long = 0, val values: PersonalProfileValues = PersonalProfileValues())
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != context.filesDir.canonicalFile &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
    }
    private fun checked(file: File) = file.absoluteFile.also {
        require(it == it.canonicalFile && it.toPath().startsWith(root.toPath()))
    }
    private val directory = checked(File(root, "native_preferences/personal_profile"))
    private val head = AtomicFile(checked(File(directory, "head.json")))
    fun snapshot(): Snapshot = synchronized(lock) {
        checked(directory); checked(head.baseFile)
        check(!checked(File(directory, "head.json.new")).exists() && !checked(File(directory, "head.json.bak")).exists()) {
            "mobile.profile.publication_unknown"
        }
        if (!head.baseFile.exists()) return@synchronized Snapshot()
        val bytes = head.openRead().use { it.readNBytes(MAX_BYTES + 1) }
        require(bytes.isNotEmpty() && bytes.size <= MAX_BYTES)
        val data = TtsVoicePackage.strictJson(bytes)
        require(data.keys().asSequence().toSet() == setOf("schema_version", "revision", "values"))
        require(data.opt("schema_version") == 1 && (data.opt("revision") is Int || data.opt("revision") is Long))
        val revision = data.getLong("revision"); require(revision in 1 until Long.MAX_VALUE)
        Snapshot(revision, PersonalProfileValues.fromJson(data.getJSONObject("values")))
    }
    fun change(before: Snapshot, values: PersonalProfileValues, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(values.validate() == values && before.revision < Long.MAX_VALUE - 1)
        check(current() && snapshot() == before) { "mobile.profile.changed" }
        checked(directory); check(directory.isDirectory || directory.mkdirs())
        val next = Snapshot(before.revision + 1, values)
        val bytes = JSONObject().put("schema_version", 1).put("revision", next.revision).put("values", values.toJson())
            .toString().toByteArray(Charsets.UTF_8)
        require(bytes.size <= MAX_BYTES)
        var output: java.io.FileOutputStream? = null
        try {
            output = head.startWrite(); output.write(bytes)
            check(current()) { "mobile.profile.changed" }
            head.finishWrite(output); output = null
        } catch (error: Exception) { output?.let(head::failWrite); throw error }
        check(snapshot() == next) { "mobile.profile.publication_unknown" }
        next
    }
    companion object { const val MAX_BYTES = 1_500_000; private val lock = Any() }
}

/** Reads once per authenticated binding; regular conversation renders perform no file IO. */
internal class MobilePersonalProfile(private val context: Context, private val binding: () -> ChatBackgroundBinding?,
    private val changed: () -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var source: ChatBackgroundBinding? = null
    private var closed = false
    private var generation = 0L
    var snapshot: PersonalProfileStore.Snapshot? = null
        private set
    var loading = false
        private set
    var saving = false
        private set
    var error: String? = null
        private set

    fun scopeKey(): String? = source?.takeIf { it.matches(binding()) }?.let { "${it.session}:${it.generation}" }
    fun values() = snapshot?.takeIf { scopeKey() != null }?.values
    fun refresh(force: Boolean = false) {
        if (closed) return
        val next = binding()
        if (!force && source?.matches(next) == true || !force && source == null && next == null) return
        val ticket = ++generation
        source = next; snapshot = null; error = null; loading = next != null; saving = false
        changed()
        if (next == null) return
        worker.execute {
            val result = runCatching { PersonalProfileStore(context, next.root).snapshot() }
            main.post {
                if (closed || ticket != generation || !next.matches(binding())) return@post
                loading = false; snapshot = result.getOrNull()
                error = if (result.isFailure) "个人资料读取失败，请重试。" else null
                changed()
            }
        }
    }
    fun save(values: PersonalProfileValues, reply: (Boolean) -> Unit) {
        val selected = source ?: return reply(false)
        val before = snapshot ?: return reply(false)
        if (closed || loading || saving || !selected.matches(binding())) return reply(false)
        val ticket = generation
        saving = true; error = null; changed()
        worker.execute {
            val result = runCatching { PersonalProfileStore(context, selected.root).change(before, values, selected.current) }
            main.post {
                if (closed || ticket != generation || !selected.matches(binding())) return@post
                saving = false; snapshot = result.getOrNull() ?: snapshot
                error = if (result.isFailure) "保存失败，输入已保留。请重试。" else null
                changed(); reply(result.isSuccess)
            }
        }
    }
    fun release() { closed = true; generation++; worker.shutdownNow(); source = null; snapshot = null }
}
