package com.yichen.android

import org.json.JSONObject

internal data class PlanningChange(val scopeKey: String, val changeCursor: Long) {
    fun nativeValue(): JSONObject = JSONObject().put("scope_key", scopeKey).put("change_cursor", changeCursor)
    fun presentationValue(): JSONObject = JSONObject().put("scopeKey", scopeKey).put("changeCursor", changeCursor)

    companion object {
        fun fromNative(value: JSONObject?): PlanningChange? {
            if (value == null || value.keys().asSequence().toSet() != setOf("scope_key", "change_cursor")) return null
            val scope = value.opt("scope_key") as? String ?: return null
            val number = value.opt("change_cursor")
            val cursor = when (number) { is Int -> number.toLong(); is Long -> number; else -> return null }
            if (scope.isBlank() || cursor !in 0L..9_007_199_254_740_991L) return null
            return PlanningChange(scope, cursor)
        }
    }
}

/** UI-thread metadata only. Storage and authority remain in the native planning owner. */
internal class PlanningChangeCoordinator(
    private val request: ((JSONObject?, String?) -> Unit) -> Unit,
    private val publish: (PlanningChange) -> Unit,
) {
    private var scope: String? = null
    private var foreground = false
    private var epoch = 0L
    private var latest: PlanningChange? = null
    private var readEpoch = -1L
    private var readError: String? = null
    private var pending = false
    private val waiters = mutableListOf<(JSONObject?, String?) -> Unit>()

    fun bind(value: String?) {
        val next = value?.takeIf { it.isNotBlank() }
        if (scope == next) return
        scope = next
        latest = null
        invalidate("component.scope_changed")
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        invalidate("planning.presentation.inactive")
    }

    fun current(): PlanningChange? = latest?.takeIf { foreground && it.scopeKey == scope }

    fun accept(value: JSONObject?): Boolean {
        val change = PlanningChange.fromNative(value) ?: return false
        if (!foreground || scope != change.scopeKey || change.changeCursor <= (latest?.changeCursor ?: -1L)) return false
        latest = change
        try { publish(change) } catch (_: Exception) { /* A projection failure does not alter a COMMIT. */ }
        return true
    }

    fun refresh(reply: (JSONObject?, String?) -> Unit = { _, _ -> }) {
        val capturedScope = scope
        if (!foreground || capturedScope == null) {
            reply(null, "planning.presentation.inactive"); return
        }
        if (readEpoch == epoch && !pending) {
            reply(if (readError == null) current()?.nativeValue() else null,
                readError ?: if (current() == null) "planning.unavailable" else null)
            return
        }
        if (waiters.size >= 32) { reply(null, "component.busy"); return }
        waiters.add(reply)
        if (pending) return
        pending = true
        readEpoch = epoch
        val ticket = epoch
        try {
            request { value, error ->
                if (ticket != epoch || scope != capturedScope || !foreground || !pending) return@request
                val change = PlanningChange.fromNative(value)
                readError = if (error != null) error else if (change?.scopeKey != capturedScope) "planning.invalid_change" else null
                if (readError == null) accept(value)
                pending = false
                complete(if (readError == null) current()?.nativeValue() else null, readError)
            }
        } catch (_: Exception) {
            if (ticket != epoch || scope != capturedScope || !pending) return
            pending = false
            readError = "planning.unavailable"
            complete(null, readError)
        }
    }

    private fun invalidate(error: String) {
        epoch++
        pending = false
        readEpoch = -1L
        readError = null
        complete(null, error)
    }

    private fun complete(value: JSONObject?, error: String?) {
        val callbacks = waiters.toList()
        waiters.clear()
        callbacks.forEach { callback ->
            try { callback(value?.let { JSONObject(it.toString()) }, error) } catch (_: Exception) { }
        }
    }
}

/** Checked again when a queued presentation call actually reaches the native bridge. */
internal data class PlanningRequestFence(val scopeKey: String?) {
    fun permits(currentScope: String?, authenticated: Boolean, closing: Boolean): Boolean =
        scopeKey != null && scopeKey == currentScope && authenticated && !closing
}
