package com.yichen.android

import android.content.Context
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.time.LocalDate

/** Forecast history belongs to the authenticated source workspace, not its temporary session. */
internal class MobileWeatherStore(context: Context, workspace: File) {
    data class Snapshot(val latest: JSONObject?, val days: Map<String, JSONObject>)
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != context.filesDir.canonicalFile &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
    }
    private fun checked(file: File) = file.absoluteFile.also {
        require(it == it.canonicalFile && it.toPath().startsWith(root.toPath()))
    }
    private val directory = checked(File(root, "native_preferences/weather"))
    private fun file(name: String) = AtomicFile(checked(File(directory, name)))

    private fun read(name: String): JSONObject? {
        checked(directory)
        val selected = file(name)
        checked(File(directory, "$name.new")); checked(File(directory, "$name.bak"))
        if (!selected.baseFile.exists() && !File(directory, "$name.bak").exists()) return null
        val bytes = selected.openRead().use { it.readNBytes(MAX_BYTES + 1) }
        require(bytes.isNotEmpty() && bytes.size <= MAX_BYTES)
        val value = TtsVoicePackage.strictJson(bytes)
        require(value.opt("schema_version") == 1)
        return value
    }

    private fun archive(year: Int): MutableMap<String, JSONObject> {
        val value = read("$year.json") ?: return sortedMapOf()
        require(value.keys().asSequence().toSet() == setOf("schema_version", "days"))
        val days = value.getJSONArray("days"); require(days.length() <= 366)
        val result = sortedMapOf<String, JSONObject>()
        repeat(days.length()) { index ->
            val day = validatedDay(days.getJSONObject(index))
            require(LocalDate.parse(day.getString("date")).year == year)
            require(result.put(day.getString("date"), day) == null)
        }
        return result
    }

    private fun latest(): JSONObject? = read("head.json")?.let {
        require(it.keys().asSequence().toSet() == setOf("schema_version", "weather"))
        validatedWindow(it.getJSONObject("weather"))
    }

    fun snapshot(from: LocalDate, through: LocalDate): Snapshot = synchronized(lock) {
        requireRange(from, through)
        val result = sortedMapOf<String, JSONObject>()
        for (year in from.year..through.year) archive(year).forEach { (date, day) ->
            if (date >= from.toString() && date <= through.toString()) result[date] = day
        }
        val current = latest()
        current?.getJSONArray("forecast")?.let { days -> repeat(days.length()) { index ->
            val day = days.getJSONObject(index); val date = day.getString("date")
            if (date >= from.toString() && date <= through.toString()) result.putIfAbsent(date, day)
        } }
        Snapshot(current, result)
    }

    private fun write(name: String, value: JSONObject, current: () -> Boolean) {
        check(current()) { "mobile.weather.scope_changed" }
        checked(directory); check(directory.isDirectory || directory.mkdirs())
        val bytes = value.toString().toByteArray(Charsets.UTF_8); require(bytes.size <= MAX_BYTES)
        val selected = file(name)
        var output: java.io.FileOutputStream? = null
        try {
            output = selected.startWrite(); output.write(bytes)
            check(current()) { "mobile.weather.scope_changed" }
            selected.finishWrite(output); output = null
        } catch (error: Exception) { output?.let(selected::failWrite); throw error }
    }

    fun commit(value: JSONObject, today: LocalDate, current: () -> Boolean): JSONObject = synchronized(lock) {
        val next = validatedWindow(value)
        require(next.getJSONObject("current").getString("date") == today.toString())
        check(current()) { "mobile.weather.scope_changed" }
        // Archive the previous window before replacing it. An already-past day is never overwritten.
        val previous = latest()?.getJSONArray("forecast") ?: JSONArray()
        val years = sortedMapOf<Int, MutableMap<String, JSONObject>>()
        repeat(previous.length()) { index ->
            val day = previous.getJSONObject(index); val date = LocalDate.parse(day.getString("date"))
            if (date < today) years.getOrPut(date.year) { archive(date.year) }.putIfAbsent(date.toString(), day)
        }
        years.forEach { (year, days) ->
            val rows = JSONArray(); days.values.forEach { rows.put(it) }
            write("$year.json", JSONObject().put("schema_version", 1).put("days", rows), current)
        }
        write("head.json", JSONObject().put("schema_version", 1).put("weather", next), current)
        next
    }

    companion object {
        private val lock = Any()
        private const val MAX_BYTES = 256 * 1024
        internal const val WINDOW_DAYS = 8
        internal fun requireRange(from: LocalDate, through: LocalDate) {
            require(from.year in 1..9999 && through.year in 1..9999 && !through.isBefore(from) &&
                java.time.temporal.ChronoUnit.DAYS.between(from, through) < 93)
        }
        private fun temperature(value: Double): Double {
            require(value.isFinite() && value in -100.0..80.0); return value
        }
        private fun code(value: Int): Int { require(value in 0..99); return value }
        internal fun validatedDay(value: JSONObject): JSONObject {
            require(value.keys().asSequence().toSet() == setOf("date", "code", "minC", "maxC", "updatedAt"))
            val date = LocalDate.parse(value.getString("date")); require(date.year in 1..9999)
            require(value.opt("code") is Int || value.opt("code") is Long)
            val low = temperature(value.getDouble("minC")); val high = temperature(value.getDouble("maxC")); require(low <= high)
            val updated = Instant.parse(value.getString("updatedAt")).toString()
            return JSONObject().put("date", date.toString()).put("code", code(value.getInt("code")))
                .put("minC", low).put("maxC", high).put("updatedAt", updated)
        }
        internal fun validatedWindow(value: JSONObject): JSONObject {
            require(value.keys().asSequence().toSet() == setOf("status", "place", "current", "forecast", "updatedAt", "attribution"))
            require(value.getString("status") == "ready" && value.isNull("place") && value.getString("attribution") == "Open-Meteo")
            val updated = Instant.parse(value.getString("updatedAt")).toString()
            val current = value.getJSONObject("current")
            require(current.keys().asSequence().toSet() == setOf("date", "code", "temperatureC"))
            val today = LocalDate.parse(current.getString("date")); require(today.year in 1..9999)
            require(current.opt("code") is Int || current.opt("code") is Long)
            val rows = value.getJSONArray("forecast"); require(rows.length() == WINDOW_DAYS)
            val forecast = JSONArray()
            repeat(rows.length()) { index ->
                val original = rows.getJSONObject(index)
                require(original.keys().asSequence().toSet() in setOf(setOf("date", "code", "minC", "maxC"),
                    setOf("date", "code", "minC", "maxC", "updatedAt")))
                val day = validatedDay(JSONObject(original.toString()).put("updatedAt", updated))
                require(day.getString("date") == today.plusDays(index.toLong()).toString())
                forecast.put(day)
            }
            return JSONObject().put("status", "ready").put("place", JSONObject.NULL)
                .put("current", JSONObject().put("date", today.toString()).put("code", code(current.getInt("code")))
                    .put("temperatureC", temperature(current.getDouble("temperatureC"))))
                .put("forecast", forecast).put("updatedAt", updated).put("attribution", "Open-Meteo")
        }
    }
}
