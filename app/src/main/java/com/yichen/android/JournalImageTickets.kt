package com.yichen.android

import android.os.SystemClock
import android.webkit.WebResourceResponse
import java.io.ByteArrayInputStream
import java.util.UUID

/** A one-use image response belonging to one attached, verified journal publication. */
internal class JournalImageTickets {
    private data class Slot(val bytes: ByteArray, val mime: String, val until: Long)
    private val slots = LinkedHashMap<String, Slot>()
    @Synchronized fun put(bytes: ByteArray, mime: String): String? {
        if (mime !in setOf("image/png", "image/jpeg", "image/webp") || bytes.size !in 1..(8 * 1024 * 1024)) return null
        val now = SystemClock.elapsedRealtime()
        slots.entries.removeAll { it.value.until <= now }
        while (slots.size >= 4 || slots.values.sumOf { it.bytes.size } + bytes.size > 12 * 1024 * 1024)
            slots.remove(slots.keys.first())
        val path = "/journal-image/" + UUID.randomUUID()
        slots[path] = Slot(bytes, mime, now + 15_000)
        return path
    }
    @Synchronized fun take(path: String): WebResourceResponse? {
        val slot = slots.remove(path) ?: return null
        if (SystemClock.elapsedRealtime() >= slot.until) return null
        return WebResourceResponse(slot.mime, null, 200, "OK", mapOf("Cache-Control" to "no-store",
            "X-Content-Type-Options" to "nosniff"), ByteArrayInputStream(slot.bytes))
    }
    @Synchronized fun clear() { slots.clear() }
}
