package com.yichen.android

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.AtomicFile
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.util.concurrent.Executors

/** Human-facing annotations, deliberately outside persona candidates and model tools. */
internal data class PersonaDisplayValues(val birthday: String? = null, val remark: String = "") {
    fun validate(): PersonaDisplayValues {
        require(remark.length <= 2000 && '\u0000' !in remark) { "mobile.persona_display.invalid" }
        require(birthday == null || birthday.matches(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")) &&
            LocalDate.parse(birthday).let { it.year in 1..9999 && !it.isAfter(LocalDate.now()) }) {
            "mobile.persona_display.invalid"
        }
        return this
    }

    fun toJson() = JSONObject().put("birthday", birthday ?: JSONObject.NULL).put("remark", remark)

    companion object {
        fun fromJson(value: JSONObject): PersonaDisplayValues {
            require(value.keys().asSequence().toSet() == setOf("birthday", "remark") &&
                (value.isNull("birthday") || value.opt("birthday") is String) && value.opt("remark") is String) {
                "mobile.persona_display.invalid"
            }
            return PersonaDisplayValues(if (value.isNull("birthday")) null else value.getString("birthday"),
                value.getString("remark")).validate()
        }
    }
}

internal class PersonaDisplayInfoStore(context: Context, workspace: File) {
    data class Snapshot(val revision: Long = 0, val values: PersonaDisplayValues = PersonaDisplayValues()) {
        fun toJson() = JSONObject().put("revision", revision).put("values", values.toJson())
    }

    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != context.filesDir.canonicalFile &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
    }
    private fun checked(file: File) = file.absoluteFile.also {
        require(it == it.canonicalFile && it.toPath().startsWith(root.toPath()))
    }
    private val directory = checked(File(root, "native_preferences/persona_display"))
    private val head = AtomicFile(checked(File(directory, "head.json")))

    fun snapshot(): Snapshot = synchronized(lock) {
        checked(directory); checked(head.baseFile)
        check(!checked(File(directory, "head.json.new")).exists() &&
            !checked(File(directory, "head.json.bak")).exists()) { "mobile.persona_display.publication_unknown" }
        if (!head.baseFile.exists()) return@synchronized Snapshot()
        val bytes = head.openRead().use { it.readNBytes(MAX_BYTES + 1) }
        require(bytes.isNotEmpty() && bytes.size <= MAX_BYTES)
        val data = TtsVoicePackage.strictJson(bytes)
        require(data.keys().asSequence().toSet() == setOf("schema_version", "revision", "values") &&
            data.opt("schema_version") == 1 && (data.opt("revision") is Int || data.opt("revision") is Long))
        val revision = data.getLong("revision")
        require(revision in 1 until Long.MAX_VALUE)
        Snapshot(revision, PersonaDisplayValues.fromJson(data.getJSONObject("values")))
    }

    fun change(expected: Long, values: PersonaDisplayValues, current: () -> Boolean): Snapshot = synchronized(lock) {
        values.validate()
        require(expected in 0 until Long.MAX_VALUE - 1) { "mobile.persona_display.invalid" }
        check(current() && snapshot().revision == expected) { "mobile.persona_display.changed" }
        checked(directory); check(directory.isDirectory || directory.mkdirs())
        val next = Snapshot(expected + 1, values)
        val bytes = next.toJson().put("schema_version", 1).toString().toByteArray(Charsets.UTF_8)
        require(bytes.size <= MAX_BYTES)
        var output: java.io.FileOutputStream? = null
        try {
            output = head.startWrite(); output.write(bytes)
            check(current()) { "mobile.persona_display.changed" }
            head.finishWrite(output); output = null
        } catch (error: Exception) { output?.let(head::failWrite); throw error }
        check(snapshot() == next) { "mobile.persona_display.publication_unknown" }
        next
    }

    companion object { private val lock = Any(); private const val MAX_BYTES = 16384 }
}

/** Explicit page reads/saves only. No prompt/tool registration, timers, or main-thread file IO. */
internal class MobilePersonaDisplayInfo(private val context: Context,
    private val binding: () -> ChatBackgroundBinding?) {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    @Volatile private var closed = false

    fun request(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        val selected = binding()
        if (closed || selected == null || !selected.current()) {
            reply(null, "mobile.persona_display.unavailable"); return
        }
        val candidate = runCatching {
            when (operation) {
                "read" -> { require(payload.length() == 0); null }
                "save" -> {
                    require(payload.keys().asSequence().toSet() == setOf("expected_revision", "values") &&
                        (payload.opt("expected_revision") is Int || payload.opt("expected_revision") is Long))
                    payload.getLong("expected_revision") to PersonaDisplayValues.fromJson(payload.getJSONObject("values"))
                }
                else -> error("mobile.persona_display.invalid")
            }
        }.getOrElse { reply(null, "mobile.persona_display.invalid"); return }
        worker.execute {
            val result = runCatching {
                check(!closed && selected.matches(binding())) { "mobile.persona_display.unavailable" }
                val store = PersonaDisplayInfoStore(context, selected.root)
                if (candidate == null) store.snapshot()
                else store.change(candidate.first, candidate.second) { !closed && selected.matches(binding()) }
            }
            main.post {
                if (closed || !selected.matches(binding())) return@post
                val snapshot = result.getOrNull()
                if (snapshot != null) reply(snapshot.toJson(), null)
                else {
                    val code = result.exceptionOrNull()?.message?.takeIf {
                        it in setOf("mobile.persona_display.changed", "mobile.persona_display.publication_unknown",
                            "mobile.persona_display.invalid", "mobile.persona_display.unavailable")
                    } ?: if (operation == "read") "mobile.persona_display.read_failed" else "mobile.persona_display.save_failed"
                    reply(null, code)
                }
            }
        }
    }

    fun release() { closed = true; worker.shutdown() }
}
