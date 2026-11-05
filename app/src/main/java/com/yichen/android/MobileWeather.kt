package com.yichen.android

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.location.LocationRequest
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.Instant
import java.time.LocalDate
import java.util.TimeZone
import java.util.concurrent.Executors
import kotlin.math.round

/** One foreground weather owner. Only an explicit refresh or a real calendar entry may acquire data. */
internal class MobileWeather(private val activity: Activity, private val binding: () -> ChatBackgroundBinding?,
    private val openConnection: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection },
    private val changed: (JSONObject) -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val manager = activity.getSystemService(LocationManager::class.java)
    private val preferences = activity.getSharedPreferences("mobile_weather", Context.MODE_PRIVATE)
    @Volatile private var enabled = preferences.getBoolean("enabled", false)
    @Volatile private var foreground = false
    private var registered = false
    @Volatile private var closed = false
    @Volatile private var source: ChatBackgroundBinding? = null
    @Volatile private var generation = 0L
    private var loadGeneration = 0L
    @Volatile private var inFlight = false
    private var cancellation: CancellationSignal? = null
    private var timeout: Runnable? = null
    private var providerTimeout: Runnable? = null
    private var nextAttempt = 0L
    private data class PermissionRefresh(val selected: ChatBackgroundBinding, val expires: Long, var granted: Boolean = false)
    private var permissionRefresh: PermissionRefresh? = null
    private var locationAccess: Pair<Boolean, Boolean>? = null
    private data class Cache(val latest: JSONObject? = null, val days: Map<String, JSONObject> = emptyMap())
    @Volatile private var cache = Cache()
    private val loadedRanges = mutableSetOf<Pair<LocalDate, LocalDate>>()
    @Volatile private var refreshFailed = false
    private var lastPublished = ""
    private var dialog: AlertDialog? = null
    @Volatile private var connection: HttpURLConnection? = null
    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) { sync(); notifyChanged(force = true) }
    }
    fun isEnabled() = enabled
    fun canRefreshExplicit() = !closed && foreground && source?.matches(binding()) == true && !inFlight && permissionRefresh == null
    private fun permitted() = activity.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
    private fun locationOn() = runCatching { manager.isLocationEnabled }.getOrDefault(false)
    private fun empty(status: String) = JSONObject().put("status", status)
        .put("place", JSONObject.NULL).put("current", JSONObject.NULL).put("forecast", JSONArray())
        .put("updatedAt", JSONObject.NULL).put("attribution", "Open-Meteo")
        .put("stale", false).put("refreshStatus", "idle")
    private fun notifyChanged(force: Boolean = false) {
        val value = snapshot(); val serialized = value.toString()
        if (!force && serialized == lastPublished) return
        lastPublished = serialized; changed(value)
    }
    fun snapshot(from: LocalDate = LocalDate.now(), through: LocalDate = from.plusDays(7)): JSONObject {
        MobileWeatherStore.requireRange(from, through)
        val selected = source; val ticket = loadGeneration
        if (closed || !foreground || selected == null || !selected.matches(binding()) || !enabled) return empty("off")
        val cachedState = cache
        val today = LocalDate.now().toString()
        val current = cachedState.latest?.optJSONObject("current")?.takeIf { it.optString("date") == today }
        val forecast = JSONArray()
        cachedState.days.forEach { (date, day) -> if (date >= from.toString() && date <= through.toString()) {
            forecast.put(JSONObject(day.toString()).put("historical", date < today))
        } }
        val updated = cachedState.latest?.optString("updatedAt")?.takeIf { it.isNotBlank() }
        val stale = refreshFailed || updated?.let {
            runCatching { Instant.parse(it).plusMillis(STALE_MS).isBefore(Instant.now()) }.getOrDefault(true)
        } == true || cachedState.latest?.optJSONObject("current")?.optString("date")?.let { it != today } == true
        val cached = current != null || forecast.length() > 0
        // Location gates new acquisition, not reading this identity's saved weather.
        val state = when {
            cached -> "ready"
            !locationOn() -> "off"
            !permitted() -> "permission_required"
            inFlight -> "loading"
            else -> "unavailable"
        }
        val value = empty(state)
            .put("current", current?.let { JSONObject(it.toString()) } ?: JSONObject.NULL)
            .put("forecast", forecast).put("updatedAt", updated ?: JSONObject.NULL).put("stale", cached && stale)
            .put("refreshStatus", if (inFlight) "loading" else if (refreshFailed) "failed" else "idle")
        return if (ticket == loadGeneration && !closed && selected.matches(binding()) && foreground && enabled) value else empty("off")
    }
    fun summary(): String {
        val value = snapshot(); val today = LocalDate.now().toString()
        val current = value.optJSONObject("current")?.takeIf { it.optString("date") == today }
        val forecast = value.getJSONArray("forecast")
        val cachedDay = (0 until forecast.length()).asSequence().map { forecast.getJSONObject(it) }
            .firstOrNull { it.optString("date") == today }
        val content = if (current != null) "${weatherName(current.optInt("code"))} ${round(current.optDouble("temperatureC")).toInt()}°C"
            else if (cachedDay != null) "${weatherName(cachedDay.optInt("code"))} ${round(cachedDay.optDouble("minC")).toInt()}~${round(cachedDay.optDouble("maxC")).toInt()}°C"
            else return ""
        val stale = if (value.optBoolean("stale")) " · 旧数据" else ""
        return content + stale
    }
    /** Passive synchronization and broadcasts update fences/storage only, never location or network. */
    fun sync() {
        if (closed) return
        val next = binding()
        if (source?.matches(next) != true && (source != null || next != null)) {
            permissionRefresh = null
            cancel(); loadGeneration++; cache = Cache(); loadedRanges.clear(); source = next
            nextAttempt = 0; refreshFailed = false
            if (next != null) loadRange()
        }
        val access = permitted() to locationOn()
        if (locationAccess != access && !inFlight) nextAttempt = 0
        locationAccess = access
        permissionRefresh?.let {
            if (!enabled || !it.selected.matches(next) || SystemClock.elapsedRealtime() > it.expires) permissionRefresh = null
        }
        if (next == null || !foreground || !enabled || !access.first || !access.second) cancel()
        notifyChanged()
    }
    fun loadRange(from: LocalDate = LocalDate.now(), through: LocalDate = from.plusDays(7)) {
        MobileWeatherStore.requireRange(from, through)
        val selected = source ?: return
        val range = from to through
        if (closed || !selected.matches(binding()) || !loadedRanges.add(range)) return
        val ticket = loadGeneration
        worker.execute {
            val result = runCatching {
                check(!closed && selected.matches(binding()))
                MobileWeatherStore(activity, selected.root).snapshot(from, through)
            }
            main.post {
                if (closed || ticket != loadGeneration || !selected.matches(binding())) return@post
                result.getOrNull()?.let { loaded ->
                    val before = cache
                    val latest = if (before.latest == null || loaded.latest?.let { Instant.parse(it.getString("updatedAt"))
                            .isAfter(Instant.parse(before.latest.getString("updatedAt"))) } == true) loaded.latest else before.latest
                    cache = Cache(latest, before.days.toSortedMap().apply { putAll(loaded.days) })
                }
                notifyChanged(force = true)
            }
        }
    }
    fun refreshExplicit() {
        sync()
        if (!canRefreshExplicit()) return
        if (!enabled) { configure(refreshRequested = true); return }
        if (!permitted()) { requestWeatherPermission(refreshRequested = true); return }
        if (!locationOn()) { showLocationSettings(); return }
        attemptRefresh()
    }
    fun calendarOpened() = attemptRefresh()
    private fun attemptRefresh() {
        sync()
        if (!foreground) return
        if (closed || source?.matches(binding()) != true || !enabled || !locationOn() || !permitted() || inFlight ||
            SystemClock.elapsedRealtime() < nextAttempt) return
        requestLocation()
    }
    fun setForeground(value: Boolean) {
        if (closed) return
        if (foreground != value) {
            foreground = value
            if (value && !registered) {
                activity.registerReceiver(receiver, IntentFilter(LocationManager.MODE_CHANGED_ACTION).apply {
                    addAction(LocationManager.PROVIDERS_CHANGED_ACTION)
                    addAction(Intent.ACTION_DATE_CHANGED); addAction(Intent.ACTION_TIMEZONE_CHANGED)
                }, Context.RECEIVER_NOT_EXPORTED)
                registered = true
            } else if (!value) {
                cancel()
                if (registered) { activity.unregisterReceiver(receiver); registered = false }
            }
        }
        sync()
        if (value) continuePermissionRefresh()
    }
    /** A system permission dialog may pause us; a real stop must abandon its pending user action. */
    fun stopped() { permissionRefresh = null; setForeground(false) }
    private fun valid(ticket: Long) = !closed && foreground && ticket == generation &&
        source?.matches(binding()) == true && enabled && permitted() && locationOn()
    private fun requestLocation() {
        val ticket = ++generation
        inFlight = true; refreshFailed = false; nextAttempt = SystemClock.elapsedRealtime() + RETRY_MS
        notifyChanged()
        timeout = Runnable { if (valid(ticket)) fail(ticket) }.also { main.postDelayed(it, 25_000) }
        try {
            val providers = manager.getProviders(true)
            val available = listOf("fused", LocationManager.NETWORK_PROVIDER).filter { it in providers }
            if (available.isEmpty()) { fail(ticket); return }
            requestProvider(ticket, available, 0)
        } catch (_: Exception) { fail(ticket) }
    }
    private fun usable(location: Location?): Boolean = location != null && location.latitude.isFinite() &&
        location.longitude.isFinite() && location.latitude in -90.0..90.0 && location.longitude in -180.0..180.0 &&
        SystemClock.elapsedRealtimeNanos() - location.elapsedRealtimeNanos in 0L..15L * 60 * 1_000_000_000
    private fun requestProvider(ticket: Long, providers: List<String>, index: Int) {
        if (!valid(ticket)) return
        val provider = providers[index]
        val signal = CancellationSignal(); cancellation = signal
        fun finish(location: Location?) {
            if (!valid(ticket) || cancellation !== signal) return
            providerTimeout?.let(main::removeCallbacks); providerTimeout = null
            cancellation = null; signal.cancel()
            // Only an authorized refresh may consume this permission-filtered, recent platform cache.
            val selected = location?.takeIf(::usable) ?: runCatching { manager.getLastKnownLocation(provider) }
                .getOrNull()?.takeIf(::usable)
            if (selected != null) fetch(ticket, selected)
            else if (index + 1 < providers.size) requestProvider(ticket, providers, index + 1)
            else fail(ticket)
        }
        providerTimeout = Runnable { finish(null) }.also { main.postDelayed(it, LOCATION_TIMEOUT_MS) }
        try {
            val request = LocationRequest.Builder(0L).setQuality(LocationRequest.QUALITY_LOW_POWER)
                .setDurationMillis(LOCATION_TIMEOUT_MS).setMaxUpdates(1).build()
            manager.getCurrentLocation(provider, request, signal, activity.mainExecutor) { finish(it) }
        } catch (_: Exception) { finish(null) }
    }
    private fun fetch(ticket: Long, location: Location) {
        val selected = source ?: return
        // A one-kilometre grid is sufficient; no coordinates enter storage, Web or model results.
        val latitude = round(location.latitude * 100) / 100
        val longitude = round(location.longitude * 100) / 100
        worker.execute {
            val result = runCatching {
                check(valid(ticket))
                val zone = TimeZone.getDefault().id
                val url = URL("https://api.open-meteo.com/v1/forecast?latitude=$latitude&longitude=$longitude" +
                    "&current=temperature_2m,weather_code&daily=weather_code,temperature_2m_max,temperature_2m_min" +
                    "&forecast_days=8&timezone=" + URLEncoder.encode(zone, "UTF-8"))
                val http = openConnection(url).apply {
                    connectTimeout = 6000; readTimeout = 8000; instanceFollowRedirects = false
                    setRequestProperty("Accept", "application/json"); setRequestProperty("User-Agent", "Yichen-Android-Weather/1")
                }
                connection = http
                try {
                    check(valid(ticket)); require(http.responseCode == 200)
                    val bytes = http.inputStream.use { it.readNBytes(128 * 1024 + 1) }
                    require(bytes.isNotEmpty() && bytes.size <= 128 * 1024)
                    val value = parseForecast(JSONObject(String(bytes, Charsets.UTF_8)))
                    check(valid(ticket))
                    MobileWeatherStore(activity, selected.root).commit(value, LocalDate.now()) {
                        valid(ticket) && selected.matches(binding())
                    }
                } finally { http.disconnect(); if (connection === http) connection = null }
            }
            main.post {
                if (!valid(ticket)) return@post
                val value = result.getOrNull()
                if (value == null) fail(ticket) else {
                    val days = cache.days.toSortedMap()
                    value.getJSONArray("forecast").let { rows -> repeat(rows.length()) { index ->
                        val day = rows.getJSONObject(index); val date = day.getString("date")
                        if (date >= LocalDate.now().toString() || !days.containsKey(date)) days[date] = day
                    } }
                    cache = Cache(value, days)
                    inFlight = false; refreshFailed = false; loadedRanges.clear()
                    nextAttempt = SystemClock.elapsedRealtime() + MIN_REFRESH_MS
                    timeout?.let(main::removeCallbacks); timeout = null; cancellation = null
                    notifyChanged()
                }
            }
        }
    }
    private fun fail(ticket: Long) { if (valid(ticket)) { cancel(); refreshFailed = true; notifyChanged() } }
    private fun cancel() {
        generation++; cancellation?.cancel(); cancellation = null
        providerTimeout?.let(main::removeCallbacks); providerTimeout = null
        timeout?.let(main::removeCallbacks); timeout = null; inFlight = false
        connection?.disconnect(); connection = null
    }
    private fun requestWeatherPermission(refreshRequested: Boolean) {
        val selected = source ?: return
        if (closed || !foreground || !selected.matches(binding()) || !enabled || permitted()) return
        if (refreshRequested) permissionRefresh = PermissionRefresh(selected, SystemClock.elapsedRealtime() + PERMISSION_REFRESH_MS)
        notifyChanged(force = true)
        try { activity.requestPermissions(arrayOf(Manifest.permission.ACCESS_COARSE_LOCATION), REQUEST_CODE) }
        catch (_: Exception) { permissionRefresh = null; refreshFailed = true; notifyChanged(force = true) }
    }
    private fun continuePermissionRefresh() {
        val pending = permissionRefresh ?: return
        if (!pending.granted || !foreground) return
        permissionRefresh = null
        if (closed || !enabled || !pending.selected.matches(binding()) || SystemClock.elapsedRealtime() > pending.expires) return
        attemptRefresh()
    }
    private fun showLocationSettings() {
        dialog?.dismiss()
        dialog = AlertDialog.Builder(activity).setTitle("系统定位未开启")
            .setMessage("可在系统设置中开启定位后，再次刷新天气。")
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton("系统定位设置") { _, _ -> activity.startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) }
            .create().also { it.show() }
    }
    fun configure() = configure(refreshRequested = false)
    private fun configure(refreshRequested: Boolean) {
        if (closed || binding() == null) return
        dialog?.dismiss()
        val builder = AlertDialog.Builder(activity).setTitle("天气 · Open-Meteo")
        if (enabled && !permitted()) {
            builder.setMessage("天气仅需前台大致位置，不申请精确或后台定位权限。")
                .setNegativeButton(android.R.string.cancel, null)
                .setNeutralButton("权限设置") { _, _ -> activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:${activity.packageName}"))) }
                .setPositiveButton("允许大致位置") { _, _ -> requestWeatherPermission(refreshRequested) }
        } else if (enabled) builder.setItems(arrayOf("刷新天气", "关闭天气", "系统定位设置")) { _, which ->
            when (which) {
                0 -> refreshExplicit()
                1 -> { enabled = false; preferences.edit().putBoolean("enabled", false).apply(); nextAttempt = 0; sync() }
                2 -> activity.startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
            }
        } else builder.setMessage("天气仅在点击刷新或打开日历时尝试获取。前台大致位置粗化后仅发送至 Open-Meteo，不保存位置或发送个人资料；侧栏与日历共用缓存。系统定位关闭后停止获取，已有天气继续显示；刷新成功才覆盖缓存，失败保留旧数据。")
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton("开启") { _, _ ->
                enabled = true; preferences.edit().putBoolean("enabled", true).apply()
                nextAttempt = 0; refreshFailed = false
                sync()
                if (refreshRequested) refreshExplicit()
                else if (!locationOn()) activity.startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
                else if (!permitted()) requestWeatherPermission(refreshRequested = false)
            }
        dialog = builder.create().also { it.show() }
    }
    fun permissionResult(code: Int, permissions: Array<out String> = emptyArray(), grants: IntArray = intArrayOf()) {
        if (code != REQUEST_CODE) return
        sync()
        val pending = permissionRefresh ?: return
        val index = permissions.indexOf(Manifest.permission.ACCESS_COARSE_LOCATION)
        if (index < 0 || grants.getOrNull(index) != PackageManager.PERMISSION_GRANTED || !permitted()) {
            permissionRefresh = null; notifyChanged(force = true); return
        }
        pending.granted = true
        continuePermissionRefresh()
    }
    fun release() {
        closed = true; permissionRefresh = null; loadGeneration++; cancel(); dialog?.dismiss()
        if (registered) { activity.unregisterReceiver(receiver); registered = false }
        cache = Cache(); source = null; loadedRanges.clear(); worker.shutdownNow()
    }
    companion object {
        const val REQUEST_CODE = 819
        private const val STALE_MS = 90L * 60 * 1000
        private const val MIN_REFRESH_MS = 60L * 1000
        private const val RETRY_MS = 5L * 60 * 1000
        private const val LOCATION_TIMEOUT_MS = 8_000L
        private const val PERMISSION_REFRESH_MS = 2L * 60 * 1000
        internal fun weatherName(code: Int): String = when (code) {
            0 -> "晴"; 1, 2 -> "多云"; 3 -> "阴"; 45, 48 -> "雾"
            51, 53, 55, 56, 57 -> "小雨"; 61, 63, 65, 66, 67 -> "雨"
            71, 73, 75, 77, 85, 86 -> "雪"; 80, 81, 82 -> "阵雨"; 95, 96, 99 -> "雷雨"
            else -> "天气"
        }
        internal fun parseForecast(raw: JSONObject): JSONObject {
            fun temperature(value: Double): Double { require(value.isFinite() && value in -100.0..80.0); return value }
            require(raw.getJSONObject("current_units").getString("temperature_2m") == "°C")
            val units = raw.getJSONObject("daily_units")
            require(units.getString("temperature_2m_min") == "°C" && units.getString("temperature_2m_max") == "°C")
            val current = raw.getJSONObject("current")
            val date = current.getString("time").take(10); LocalDate.parse(date)
            val daily = raw.getJSONObject("daily")
            val dates = daily.getJSONArray("time"); require(dates.length() == MobileWeatherStore.WINDOW_DAYS)
            val codes = daily.getJSONArray("weather_code"); val lows = daily.getJSONArray("temperature_2m_min")
            val highs = daily.getJSONArray("temperature_2m_max")
            require(listOf(codes.length(), lows.length(), highs.length()).all { it == dates.length() })
            val forecast = JSONArray()
            repeat(dates.length()) { index ->
                val day = dates.getString(index); LocalDate.parse(day)
                require(day == LocalDate.parse(date).plusDays(index.toLong()).toString())
                val low = temperature(lows.getDouble(index)); val high = temperature(highs.getDouble(index)); require(low <= high)
                require(codes.opt(index) is Int || codes.opt(index) is Long)
                val code = codes.getInt(index); require(code in 0..99)
                forecast.put(JSONObject().put("date", day).put("code", code).put("minC", low).put("maxC", high))
            }
            require(current.opt("weather_code") is Int || current.opt("weather_code") is Long)
            val code = current.getInt("weather_code"); require(code in 0..99)
            return JSONObject().put("status", "ready").put("place", JSONObject.NULL)
                .put("current", JSONObject().put("date", date).put("code", code)
                    .put("temperatureC", temperature(current.getDouble("temperature_2m"))))
                .put("forecast", forecast).put("updatedAt", Instant.now().toString()).put("attribution", "Open-Meteo")
        }
    }
}
